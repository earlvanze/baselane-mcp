"""Read Baselane's native reports, tax form inventory, and rent collection views."""
from datetime import timedelta
from typing import Any, Callable

from baselane_mcp.retag import RetagError, ResponseTooLarge
from baselane_mcp.graphql_mutation import prepare as prepare_mutation
from baselane_mcp.operations import _date
from baselane_mcp.service import transaction_date

CURRENT_WORKSPACE = '''query currentWorkspace { currentWorkspace { id name } }'''
BANK_INTEREST = '''query BankInterestSummary { bankSummary {
  lastMonthInterest currentMonthAccruedInterest lifetimeInterest
} }'''
CASH_FLOW = '''query CashFlow($input: CashFlowInput) {
  cashFlow(input: $input) {
    summary { netCashFlow totalExpenseAmount totalRevenueAmount categorizedTrxCount uncategorizedTrxCount }
    byMonth { date income expense }
    byCategory { name amount subCategories { name type amount subCategories { name type amount } } }
    byCategoryMonth { date cashFlowStatement { netOperatingIncome netCashFlow totalInflowOutflow }
      categories { name amount subCategories { name type amount subCategories { name type amount } } } }
  }
}'''
TAX_FORMS = '''query tax { taxForms { id bankId taxYear taxFormType externalFormId entityName } }'''
ACTIVE_TENANTS = '''query activeTenantProfiles { landLordTenantSummary { activeTenants {
  id firstName lastName phoneNumber email status hasPaymentMethod
} } }'''
TENANT_SCREENINGS = '''query GetTenantScreenings($input: TenantScreeningFilter!) {
  getTenantScreenings(input: $input) {
    id applicationLinkTinyUrl applicationLinkActive leaseAvailableDate amount unitName propertyName
    noOfApplications noOfSubmittedApplications applications { applicationStatus }
  }
}'''
CARD_SUMMARY = '''query CardSummary($page: Float, $pageSize: Float, $filter: CardFilter) {
  cardSummary(input: {page: $page, pageSize: $pageSize, filter: $filter}) {
    page pageSize total
    cardFinancials { dailySpent mtdSpent ytdCashBack }
    data { id externalId bankAccountId accountName isPhysical last4Digits nickname cardStatus
      propertyId unitId tagId entityId limit { amount frequency }
      cardFinancials { dailySpent mtdSpent ytdCashBack } }
  }
}'''
LEASE_AGREEMENTS = '''query getLeaseAgreements {
  leaseAgreements {
    id propertyUnitId tenantProfileId tenantProfileMetadata userId leaseType startDate endDate
    rentCollectionStartDate lastEditedAt state completedTags archived amount paymentStatus
    documentName propertyName propertyUnitName isArchived
    propertyUnit { id name propertyName description status rentStatus address isMultiUnitProperty }
    leases { id startDate endDate state }
  }
}'''
LEASE_AGREEMENT_DETAIL = '''query getLeaseAgreement($id: ID!) {
  leaseAgreement(id: $id) { id state isSigned manuallyUploaded isMigrated documentName }
}'''
LEASE_DOCUMENTS = '''query Documents($entityId: String!) {
  fetchDocuments(entityId: $entityId) {
    id documentEntityId documentEntityType name fileExtension size isUploaded isDeleted createdAt updatedAt
  }
}'''
ARCHIVE_TENANT = '''mutation archiveTenantProfile($tenantProfileId: Float!) {
  archiveTenantProfile(tenantProfileId: $tenantProfileId) { id status }
}'''
UPDATE_INVOICE_PAID_STATUS = '''mutation updateInvoicePaidStatus($id: ID!, $invoiceMarkedPaid: Boolean!,
  $paymentCompletedDate: String, $offlineDepositDate: String) {
  updateInvoicePaidStatus(id: $id, invoiceMarkedPaid: $invoiceMarkedPaid,
    paymentCompletedDate: $paymentCompletedDate, offlineDepositDate: $offlineDepositDate) { id }
}'''
UPDATE_TENANT = '''mutation updateTenantProfile($id: ID!, $firstName: String, $lastName: String,
  $phoneNumber: String, $email: String) {
  updateTenantProfile(id: $id, firstName: $firstName, lastName: $lastName,
    phoneNumber: $phoneNumber, email: $email) { id firstName lastName phoneNumber email }
}'''
TAX_ENTITIES = '''query GetTaxEntities { getTaxEntities { id name description type entityType firstName } }'''
ENTITIES = '''query EntityDirectory {
  entities { data { id name userInstitutionId
    accounts { id nickName accountName accountSubType accountStatus isExternal institutionName isConnected connectionState displayOrder subAccounts { id } }
    properties { id name address } createdAt updatedAt
  } unassignedPropertyCount }
}'''
UNMAPPED_TAX_ACCOUNTS = '''query GetUnmappedExternalAccounts { getUnmappedExternalAccounts {
  taxYear shouldShowBanner deadline daysLeft
  accounts { id name institutionName accountMask accountSubType suggestedEntity { id type name } }
} }'''
LEASES = '''query Leases($input: LeaseFilter!) {
  leases(input: $input) { totalCount leases {
    id state isOffline startDate endDate rentCollectionStartDate propertyName propertyAddress
    propertyUnitName propertyUnitId tenantProfileId tenantProfile { status } leaseType paymentState
    totalUnits rentAmount rentAndFeesBankAccountId
  } }
}'''
INVOICE_SUMMARY = '''query InvoiceSummary { invoiceSummary {
  invoiceCompletedSummary { amount count } invoiceFailedSummary { amount count }
  invoiceOutstandingSummary { amount count } invoiceOverdueSummary { amount count }
  invoiceProcessingSummary { amount count }
  payoutFailedBankAccounts { id nickName payoutFailedInvoice { count amount } }
} }'''
INVOICE_LIST = '''query InvoiceList($input: InvoiceListInput!) {
  invoiceList(input: $input) { count amount invoices {
    id state dueDate originalDueDate amount payoutAmount name leaseId type description
    editable isHidden isOffline invoiceNumber invoiceStateChangeDate invoiceMarkedPaid
    invoiceMarkedPaidTimestamp
    propertyUnit { unitId: id unitName: name propertyId propertyName propertyAddress: address }
    invoiceCharge { status paymentDate payoutStatus paymentTriggerType }
    lateFeeDetails { lateFeeAmount lateFeeCharged }
  } }
}'''
TAX_PACKAGE = '''mutation createTaxPackageV2($input: TaxPackageCreateInput!) {
  createTaxPackageV2(input: $input) { taxPackageStatusCode taxPackageUrl }
}'''
TAX_MAPPING = '''mutation LinkBankAccountsToTaxEntities($mappings: [LinkBankAccountTaxEntityInput!]!) {
  linkBankAccountsToTaxEntities(mappings: $mappings) { id bankAccountId taxEntityId taxYear }
}'''


def _read(request: Callable, operation: str, query: str, variables: dict, field: str, expected: type) -> Any:
    response = request({'operationName': operation, 'query': query, 'variables': variables})
    if not isinstance(response, dict) or response.get('errors') or not isinstance(response.get('data'), dict):
        raise RetagError('Baselane view request failed')
    value = response['data'].get(field)
    if not isinstance(value, expected):
        raise RetagError('Baselane view response is incomplete')
    return value


def current_workspace(request: Callable) -> dict[str, Any]:
    result = _read(request, 'currentWorkspace', CURRENT_WORKSPACE, {}, 'currentWorkspace', dict)
    if (type(result.get('id')) not in (str, int) or not str(result['id']).strip()
            or 'name' not in result or not isinstance(result['name'], (str, type(None)))):
        raise RetagError('workspace response is incomplete')
    return {'workspace': {'id': result['id'], 'name': result['name']}}


def bank_interest(request: Callable) -> dict[str, Any]:
    result = _read(request, 'BankInterestSummary', BANK_INTEREST, {}, 'bankSummary', dict)
    fields = ('lastMonthInterest', 'currentMonthAccruedInterest', 'lifetimeInterest')
    if any(field not in result or type(result[field]) not in (int, float, str, type(None)) for field in fields):
        raise RetagError('bank interest summary response is incomplete')
    return {'bank_interest': {field: result[field] for field in fields}}


def cash_flow(request: Callable, filters: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(filters, dict):
        raise ValueError('filters must be an object')
    allowed = {'from', 'to', 'propertyId', 'unitId', 'tagId', 'uncategorized', 'entityIds', 'untagged'}
    if set(filters) - allowed:
        raise ValueError('unsupported cash flow filter')
    return {'cash_flow': _read(request, 'CashFlow', CASH_FLOW, {'input': {'filter': filters}}, 'cashFlow', dict)}


def tax_forms(request: Callable) -> dict[str, Any]:
    return {'tax_forms': _read(request, 'tax', TAX_FORMS, {}, 'taxForms', list)}


def active_tenants(request: Callable) -> dict[str, Any]:
    summary = _read(request, 'activeTenantProfiles', ACTIVE_TENANTS, {}, 'landLordTenantSummary', dict)
    tenants = summary.get('activeTenants')
    if not isinstance(tenants, list) or any(not isinstance(tenant, dict) for tenant in tenants):
        raise RetagError('active tenant response is incomplete')
    return {'active_tenants': tenants}


def tenant_screenings(request: Callable) -> dict[str, Any]:
    screenings = _read(request, 'GetTenantScreenings', TENANT_SCREENINGS,
                       {'input': {'applicationLinkActive': None}}, 'getTenantScreenings', list)
    if any(not isinstance(item, dict) for item in screenings):
        raise RetagError('tenant screening response is incomplete')
    return {'tenant_screenings': screenings}


def lease_agreements(request: Callable) -> dict[str, Any]:
    agreements = _read(request, 'getLeaseAgreements', LEASE_AGREEMENTS, {}, 'leaseAgreements', list)
    if any(not isinstance(item, dict) for item in agreements):
        raise RetagError('lease agreement response is incomplete')
    return {'lease_agreements': agreements}


def lease_agreement_detail(request: Callable, agreement_id: str) -> dict[str, Any]:
    if (not isinstance(agreement_id, str) or not agreement_id or len(agreement_id) > 256
            or agreement_id != agreement_id.strip()):
        raise ValueError('agreement_id must be a nonempty ID without surrounding whitespace')
    result = _read(request, 'getLeaseAgreement', LEASE_AGREEMENT_DETAIL,
                   {'id': agreement_id}, 'leaseAgreement', dict)
    fields = ('id', 'state', 'isSigned', 'manuallyUploaded', 'isMigrated', 'documentName')
    if (type(result.get('id')) not in (str, int) or str(result['id']) != agreement_id
            or any(field not in result for field in fields)
            or any(result[field] is not None and type(result[field]) is not bool
                   for field in ('isSigned', 'manuallyUploaded', 'isMigrated'))
            or any(result[field] is not None and not isinstance(result[field], str)
                   for field in ('state', 'documentName'))):
        raise RetagError('lease agreement detail response is incomplete')
    return {'lease_agreement': {field: result[field] for field in fields}}


def lease_agreement_documents(request: Callable, agreement_id: str) -> dict[str, Any]:
    if (not isinstance(agreement_id, str) or not agreement_id or len(agreement_id) > 256
            or agreement_id != agreement_id.strip()):
        raise ValueError('agreement_id must be a nonempty ID without surrounding whitespace')
    documents = _read(request, 'Documents', LEASE_DOCUMENTS, {'entityId': agreement_id}, 'fetchDocuments', list)
    fields = ('id', 'documentEntityId', 'documentEntityType', 'name', 'fileExtension', 'size',
              'isUploaded', 'isDeleted', 'createdAt', 'updatedAt')
    result = []
    for doc in documents:
        if (not isinstance(doc, dict) or any(field not in doc for field in fields)
                or type(doc['id']) not in (str, int) or not str(doc['id']).strip()
                or type(doc['documentEntityId']) not in (str, int)
                or str(doc['documentEntityId']) != agreement_id
                or any(type(doc[field]) not in (str, int, float, bool, type(None))
                       for field in fields)):
            raise RetagError('lease document response is incomplete or inconsistent')
        result.append({field: doc[field] for field in fields})
    return {'documents': result}


def card_summary(request: Callable, page: int, page_size: int, include_hidden: bool) -> dict[str, Any]:
    if type(page) is not int or page < 1 or type(page_size) is not int or not 1 <= page_size <= 100:
        raise ValueError('page must be positive and page_size must be between 1 and 100')
    if type(include_hidden) is not bool:
        raise ValueError('include_hidden must be a boolean')
    result = _read(request, 'CardSummary', CARD_SUMMARY,
                   {'page': page, 'pageSize': page_size, 'filter': {'includeHiddenCards': include_hidden}},
                   'cardSummary', dict)
    if (not isinstance(result.get('data'), list) or
            any(not isinstance(item, dict) for item in result['data']) or
            any(type(result.get(key)) is not int or result[key] < 0 for key in ('page', 'pageSize', 'total'))):
        raise RetagError('card summary response is incomplete')
    return {'card_summary': result}


def all_cards(request: Callable, page_size: int = 9, include_hidden: bool = False) -> dict[str, Any]:
    if type(page_size) is not int or not 1 <= page_size <= 100:
        raise ValueError('page_size must be between 1 and 100')
    if type(include_hidden) is not bool:
        raise ValueError('include_hidden must be a boolean')
    while True:
        try:
            return _collect_cards(request, page_size, include_hidden)
        except ResponseTooLarge:
            if page_size == 1:
                raise
            page_size = max(1, page_size // 2)


def _collect_cards(request: Callable, page_size: int, include_hidden: bool) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    total = None
    page = 1
    while True:
        result = card_summary(request, page, page_size, include_hidden)['card_summary']
        current_total = result['total']
        if (result['page'] != page or result['pageSize'] != page_size
                or (total is not None and current_total != total)):
            raise RetagError('card pagination metadata changed or does not match the request')
        total = current_total
        batch = result['data']
        if len(batch) != min(page_size, total - len(rows)):
            raise RetagError('card page is incomplete or exceeds the reported total')
        for row in batch:
            ident = row.get('id')
            if type(ident) not in (str, int) or not str(ident).strip():
                raise RetagError('card record is missing an ID')
            ident = str(ident)
            if ident in seen:
                raise RetagError('duplicate card ID during pagination')
            seen.add(ident)
        rows.extend(batch)
        if len(rows) == total:
            return {'cards': rows, 'total_count': total, 'pages_read': page, 'page_size': page_size,
                    'note': 'Counts and IDs were checked, but concurrent changes may still go undetected.'}
        page += 1


def prepare_tenant_archive(tenant_profile_id: int, intent_id: str | None = None) -> dict[str, Any]:
    if type(tenant_profile_id) is not int or not 1 <= tenant_profile_id <= 2**53 - 1:
        raise ValueError('tenant_profile_id must be a positive, exactly representable integer')
    result = prepare_mutation(ARCHIVE_TENANT, {'tenantProfileId': tenant_profile_id}, intent_id)
    result['note'] = ('Preview only. Review the tenant, associated leases, and exact request before approval. '
                      'The preview does not check the current tenant status or effects of archiving.')
    return result


def prepare_invoice_paid_status(invoice_id: str, marked_paid: bool, payment_completed_date: str | None,
                                offline_deposit_date: str | None, intent_id: str | None = None) -> dict[str, Any]:
    if (not isinstance(invoice_id, str) or not invoice_id.strip()
            or invoice_id != invoice_id.strip() or len(invoice_id) > 256):
        raise ValueError('invoice_id must be a nonempty ID without surrounding whitespace')
    if type(marked_paid) is not bool:
        raise ValueError('marked_paid must be a boolean')
    for value in (payment_completed_date, offline_deposit_date):
        if value is not None:
            _date(value)
    result = prepare_mutation(UPDATE_INVOICE_PAID_STATUS, {'id': invoice_id, 'invoiceMarkedPaid': marked_paid,
                              'paymentCompletedDate': payment_completed_date,
                              'offlineDepositDate': offline_deposit_date}, intent_id)
    result['note'] = ('Preview only. Verify the invoice, payment and dates before approval. '
                      'Current status and effects are not checked; null dates may clear existing values.')
    return result


def prepare_tenant_profile_update(tenant_profile_id: str, first_name: str | None, last_name: str | None,
                                  phone_number: str | None, email: str | None,
                                  intent_id: str | None = None) -> dict[str, Any]:
    if (not isinstance(tenant_profile_id, str) or not tenant_profile_id.strip()
            or tenant_profile_id != tenant_profile_id.strip() or len(tenant_profile_id) > 256):
        raise ValueError('tenant_profile_id must be a nonempty ID without surrounding whitespace')
    values = (first_name, last_name, phone_number, email)
    if any(value is not None and (not isinstance(value, str) or len(value) > 1024) for value in values):
        raise ValueError('tenant fields must be strings of at most 1024 characters or null')
    result = prepare_mutation(UPDATE_TENANT, {'id': tenant_profile_id, 'firstName': first_name,
                              'lastName': last_name, 'phoneNumber': phone_number, 'email': email}, intent_id)
    result['note'] = ('Preview only. Review all four fields and the tenant before approval; null or empty values '
                      'may clear existing details. Current values and effects are not checked.')
    return result


def tax_entities(request: Callable) -> dict[str, Any]:
    return {'tax_entities': _read(request, 'GetTaxEntities', TAX_ENTITIES, {}, 'getTaxEntities', list)}


def entities(request: Callable) -> dict[str, Any]:
    result = _read(request, 'EntityDirectory', ENTITIES, {}, 'entities', dict)
    rows = result.get('data')
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise RetagError('entity directory response is incomplete')
    seen = set()
    for row in rows:
        ident = row.get('id')
        if type(ident) not in (str, int) or not str(ident).strip() or str(ident) in seen:
            raise RetagError('entity directory contains a missing or duplicate ID')
        seen.add(str(ident))
    if type(result.get('unassignedPropertyCount')) is not int or result['unassignedPropertyCount'] < 0:
        raise RetagError('entity directory response is incomplete')
    return {'entities': rows, 'unassigned_property_count': result['unassignedPropertyCount']}


def unmapped_tax_accounts(request: Callable) -> dict[str, Any]:
    result = _read(request, 'GetUnmappedExternalAccounts', UNMAPPED_TAX_ACCOUNTS, {}, 'getUnmappedExternalAccounts', dict)
    if not isinstance(result.get('accounts'), list):
        raise RetagError('tax account mapping response is incomplete')
    return {'unmapped_accounts': result}


def prepare_tax_account_mappings(mappings: list[dict[str, Any]], intent_id: str | None = None) -> dict[str, Any]:
    if not isinstance(mappings, list) or not mappings:
        raise ValueError('mappings must be a nonempty list')
    accounts = set()
    for mapping in mappings:
        if not isinstance(mapping, dict) or set(mapping) != {'externalBankAccountId', 'taxEntityId', 'taxEntityMappingType'}:
            raise ValueError('each mapping must contain externalBankAccountId, taxEntityId, and taxEntityMappingType')
        for key in ('externalBankAccountId', 'taxEntityId'):
            if type(mapping[key]) is not int or not 1 <= mapping[key] <= 2**31 - 1:
                raise ValueError(f'{key} must be a positive GraphQL integer')
        if mapping['taxEntityMappingType'] not in ('BASELANE', 'CUSTOM'):
            raise ValueError('taxEntityMappingType must be BASELANE or CUSTOM')
        if mapping['externalBankAccountId'] in accounts:
            raise ValueError('external account IDs must be distinct')
        accounts.add(mapping['externalBankAccountId'])
    result = prepare_mutation(TAX_MAPPING, {'mappings': mappings}, intent_id)
    result['note'] = ('Preview only. Review the current unmapped accounts, entities, and exact request; '
                      'approve it before applying with apply_live_graphql_mutation. '
                      'The preview does not verify the selected accounts or entities.')
    return result


def prepare_tax_receipts_package(transaction_ids: list[str], start_date: str, end_date: str,
                                 entity_ids: list[str] | None = None, intent_id: str | None = None) -> dict[str, Any]:
    def checked_ids(value, name):
        if (not isinstance(value, list) or not value or
                any(not isinstance(item, str) or not item.strip() for item in value) or
                len(set(value)) != len(value)):
            raise ValueError(f'{name} must be a nonempty list of distinct IDs')
        return value
    checked_ids(transaction_ids, 'transaction_ids')
    if entity_ids is not None:
        checked_ids(entity_ids, 'entity_ids')
    if _date(start_date) > _date(end_date):
        raise ValueError('start_date must not be after end_date')
    package_input = {'trxIds': transaction_ids, 'fromDate': start_date, 'toDate': end_date}
    if entity_ids is not None:
        package_input['entityIds'] = entity_ids
    result = prepare_mutation(TAX_PACKAGE, {'input': package_input}, intent_id)
    result['note'] = ('Preview only. Review the exact request and approve it before applying with '
                      'apply_live_graphql_mutation. The returned package URL is private; '
                      'its contents and successful download are not independently verified.')
    return result


def leases(request: Callable, states: list[str], page: int, page_size: int,
           tenant_profile_id: str | None = None) -> dict[str, Any]:
    if not isinstance(states, list) or not states or any(not isinstance(s, str) or not s.strip() for s in states):
        raise ValueError('states must be a nonempty list of lease states')
    if type(page) is not int or page < 1 or type(page_size) is not int or not 1 <= page_size <= 100:
        raise ValueError('page must be positive and page_size must be between 1 and 100')
    if tenant_profile_id is not None and (not isinstance(tenant_profile_id, str) or not tenant_profile_id.strip()
                                          or tenant_profile_id != tenant_profile_id.strip()):
        raise ValueError('tenant_profile_id must be a nonempty ID without surrounding whitespace')
    filters = {'state': states, 'page': page, 'pageLimit': page_size}
    if tenant_profile_id is not None:
        filters['tenantProfileId'] = tenant_profile_id
    result = _read(request, 'Leases', LEASES, {'input': filters}, 'leases', dict)
    if type(result.get('totalCount')) is not int or not isinstance(result.get('leases'), list):
        raise RetagError('lease response is incomplete')
    if tenant_profile_id is not None and any(
            not isinstance(row, dict) or type(row.get('tenantProfileId')) not in (str, int)
            or str(row['tenantProfileId']) != tenant_profile_id for row in result['leases']):
        raise RetagError('lease response contains a record outside the requested tenant')
    return {'leases': result['leases'], 'total_count': result['totalCount'], 'page': page, 'page_size': page_size,
            'note': 'Results may change between pages.'}


def all_leases(request: Callable, states: list[str], page_size: int = 100,
               tenant_profile_id: str | None = None) -> dict[str, Any]:
    if type(page_size) is not int or not 1 <= page_size <= 100:
        raise ValueError('page_size must be between 1 and 100')
    while True:
        try:
            return _collect_leases(request, states, page_size, tenant_profile_id)
        except ResponseTooLarge:
            if page_size == 1:
                raise
            page_size = max(1, page_size // 2)


def _collect_leases(request: Callable, states: list[str], page_size: int, tenant_profile_id: str | None = None) -> dict[str, Any]:
    rows = []
    seen = set()
    total = None
    page = 1
    while True:
        result = leases(request, states, page, page_size, tenant_profile_id)
        current_total = result['total_count']
        if current_total < 0 or (total is not None and current_total != total):
            raise RetagError('lease total changed or is invalid during pagination')
        total = current_total
        batch = result['leases']
        if len(batch) != min(page_size, total - len(rows)):
            raise RetagError('lease page is incomplete or exceeds the reported total')
        for row in batch:
            if not isinstance(row, dict):
                raise RetagError('lease page contains an invalid record')
            ident = row.get('id')
            if isinstance(ident, bool) or not isinstance(ident, (str, int)) or not str(ident).strip():
                raise RetagError('lease record is missing an ID')
            ident = str(ident)
            if ident in seen:
                raise RetagError('duplicate lease ID during pagination')
            seen.add(ident)
        rows.extend(batch)
        if len(rows) == total:
            return {'leases': rows, 'total_count': total, 'pages_read': page, 'page_size': page_size,
                    'note': 'Counts and IDs were checked, but concurrent changes may still go undetected.'}
        page += 1


def invoice_summary(request: Callable) -> dict[str, Any]:
    return {'invoice_summary': _read(request, 'InvoiceSummary', INVOICE_SUMMARY, {}, 'invoiceSummary', dict)}


def invoices(request: Callable, lease_id: str | None = None, invoice_id: str | None = None,
             state: str | None = None, start_date: str | None = None, end_date: str | None = None,
             date_type: str = 'DUE_DATE') -> dict[str, Any]:
    if date_type not in ('DUE_DATE', 'PAYMENT_DATE'):
        raise ValueError('date_type must be DUE_DATE or PAYMENT_DATE')
    start = _date(start_date) if start_date is not None else None
    end = _date(end_date) if end_date is not None else None
    if start is not None and end is not None and start > end:
        raise ValueError('start_date must not be after end_date')
    filters = {'dateType': date_type}
    if start_date is not None:
        filters['fromDate'] = start_date
    if end_date is not None:
        filters['toDate'] = end_date
    for key, value in (('leaseId', lease_id), ('invoiceId', invoice_id), ('state', state)):
        if value is not None:
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f'{key} must be a nonempty string')
            filters[key] = value
    result = _read(request, 'InvoiceList', INVOICE_LIST, {'input': filters}, 'invoiceList', dict)
    if (not isinstance(result.get('invoices'), list) or type(result.get('count')) is not int
            or result['count'] < len(result['invoices'])
            or any(not isinstance(row, dict) for row in result['invoices'])):
        raise RetagError('invoice response is incomplete')
    for row in result['invoices']:
        for field, requested in (('id', invoice_id), ('leaseId', lease_id)):
            if requested is not None and (not isinstance(row, dict)
                    or type(row.get(field)) not in (str, int) or str(row[field]) != requested):
                label = 'invoice' if field == 'id' else 'lease'
                raise RetagError(f'invoice response contains a record outside the requested {label}')
        if start is not None or end is not None:
            charge = row.get('invoiceCharge')
            value = (row.get('dueDate') if date_type == 'DUE_DATE' else
                     charge.get('paymentDate') if isinstance(charge, dict) else None)
            try:
                actual_date = transaction_date(value)
            except ValueError as exc:
                raise RetagError('invoice response contains a missing or invalid requested date') from exc
            if (start is not None and actual_date < start) or (end is not None and actual_date > end):
                raise RetagError('invoice response contains a record outside the requested date range')
    return {'invoices': result['invoices'], 'count': result['count'], 'amount': result.get('amount')}


def invoices_by_due_date(request: Callable, start_date: str, end_date: str,
                         lease_id: str | None = None, state: str | None = None) -> dict[str, Any]:
    """Split oversized invoice reads into nonoverlapping inclusive due-date ranges."""
    return _invoices_by_date(request, start_date, end_date, lease_id, state, 'DUE_DATE')


def invoices_by_payment_date(request: Callable, start_date: str, end_date: str,
                             lease_id: str | None = None, state: str | None = None) -> dict[str, Any]:
    """Split oversized invoice reads into nonoverlapping inclusive payment-date ranges."""
    return _invoices_by_date(request, start_date, end_date, lease_id, state, 'PAYMENT_DATE')


def _invoices_by_date(request, start_date, end_date, lease_id, state, date_type):
    date_label = 'due' if date_type == 'DUE_DATE' else 'payment'
    def row_date(invoice):
        if date_type == 'DUE_DATE':
            return transaction_date(invoice.get('dueDate'))
        charge = invoice.get('invoiceCharge')
        return transaction_date(charge.get('paymentDate') if isinstance(charge, dict) else None)

    start, end = _date(start_date), _date(end_date)
    if start > end:
        raise ValueError('start_date must not be after end_date')
    pending = [(start, end, ())]
    rows, seen = [], set()
    split_counts = {}
    windows = 0
    while pending:
        first, last, ancestors = pending.pop()
        try:
            result = invoices(request, lease_id=lease_id, state=state,
                              start_date=first.isoformat(), end_date=last.isoformat(), date_type=date_type)
        except ResponseTooLarge:
            if first == last:
                raise
            result = None
        if result is None or (result['count'] > len(result['invoices']) and first != last):
            if result is not None:
                key = (first, last)
                split_counts[key] = [result['count'], 0]
                ancestors = (*ancestors, key)
            middle = first + timedelta(days=(last - first).days // 2)
            pending.append((middle + timedelta(days=1), last, ancestors))
            pending.append((first, middle, ancestors))
            continue
        batch = result['invoices']
        if result['count'] < 0 or result['count'] != len(batch):
            raise RetagError('invoice window count does not match returned records')
        for invoice in batch:
            if not isinstance(invoice, dict):
                raise RetagError('invoice window contains an invalid record')
            if lease_id is not None and (type(invoice.get('leaseId')) not in (str, int)
                                         or str(invoice['leaseId']) != lease_id):
                raise RetagError('invoice window contains a record outside the requested lease')
            ident = invoice.get('id')
            if type(ident) not in (str, int) or not str(ident).strip() or str(ident) in seen:
                raise RetagError('invoice window contains a missing or duplicate ID')
            try:
                date = row_date(invoice)
            except ValueError as exc:
                raise RetagError(f'invoice window contains an invalid {date_label} date') from exc
            if not first <= date <= last:
                raise RetagError(f'invoice {date_label} date is outside the requested window')
            seen.add(str(ident))
        rows.extend(batch)
        for key in ancestors:
            split_counts[key][1] += len(batch)
        windows += 1
    if any(expected != actual for expected, actual in split_counts.values()):
        raise RetagError('invoice count changed while splitting a window')
    rows.sort(key=lambda row: (row_date(row), str(row['id'])))
    return {'invoices': rows, 'count': len(rows), 'windows_read': windows,
            'start_date': start_date, 'end_date': end_date,
            'note': (f'Counts, IDs and {date_label} dates are checked for each window, but concurrent changes or '
                     f'Baselane filtering behavior can still cause omissions. Invoices without {date_label} dates are excluded.')}
