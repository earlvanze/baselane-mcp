"""List monthly bank statements and save listed ones as PDFs."""
import re

from baselane_mcp.baselane_views import _read
from baselane_mcp.retag import RetagError
from baselane_mcp.service import InconsistentSnapshot, collect_transactions
from baselane_mcp.tax_pdf import UNIT_ID, _download_unit_pdf, _save_new_private_pdf

STATEMENTS_QUERY = '''query statements($filter: StatementFilter, $page: Float, $pageSize: Float, $sort: StatementSort) {
  statements(input: {filter: $filter, page: $page, pageSize: $pageSize, sort: $sort}) {
    data { id bankAccountId period unitStatementId bankPartner } page pageSize total
  }
}'''
ACCOUNTS_QUERY = '''query StatementAccounts {
  bankAccounts { id userInstitutionId subAccounts { id userInstitutionId } }
}'''
PERIOD = re.compile(r'\d{4}-(?:0[1-9]|1[0-2])')


def _id(value, name):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f'{name} must be a nonempty ID without surrounding whitespace')
    return value


def _statements(request):
    def page(number, size):
        data = _read(request, 'statements', STATEMENTS_QUERY, {'page': number, 'pageSize': size}, 'statements', dict)
        return data.get('data'), data.get('total')
    try:
        rows = collect_transactions(page, 200)
    except InconsistentSnapshot as exc:
        raise RetagError(f'statement list is incomplete: {exc}') from exc
    result = []
    for row in rows:
        account, period, external = row.get('bankAccountId'), row.get('period'), row.get('unitStatementId')
        if type(account) not in (str, int) or not isinstance(period, str) or not PERIOD.fullmatch(period):
            raise RetagError('statement response is incomplete')
        result.append({'statement_id': str(row['id']), 'bank_account_id': str(account), 'period': period,
                       'bank_partner': row.get('bankPartner'), 'external_id': external if isinstance(external, str) and UNIT_ID.fullmatch(external) else None})
    return sorted(result, key=lambda r: (r['bank_account_id'], r['period'], r['statement_id']))


def _public(row):
    return {**{k: v for k, v in row.items() if k != 'external_id'}, 'downloadable': row['external_id'] is not None}


def list_statements(request, bank_account_id=None, offset=0, limit=500):
    if bank_account_id is not None:
        _id(bank_account_id, 'bank_account_id')
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError('offset must be nonnegative and limit must be from 1 to 500')
    rows = [r for r in _statements(request) if bank_account_id in (None, r['bank_account_id'])]
    shown = rows[offset:offset + limit]
    return {'statements': [_public(r) for r in shown], 'total': len(rows), 'offset': offset,
            'truncated': offset + len(shown) < len(rows)}


def review_statement_months(request, bank_account_id, saved_periods):
    """Report offered months that are not saved. A gap in Baselane's own list is shown separately."""
    _id(bank_account_id, 'bank_account_id')
    if not isinstance(saved_periods, list) or any(not isinstance(p, str) or not PERIOD.fullmatch(p) for p in saved_periods):
        raise ValueError('saved_periods must be a list of YYYY-MM months')
    saved = set(saved_periods)
    offered = [r for r in _statements(request) if r['bank_account_id'] == bank_account_id]
    if not offered:
        raise RetagError('Baselane lists no statements for this bank account')
    periods = {r['period'] for r in offered}
    number = {p: int(p[:4]) * 12 + int(p[5:]) - 1 for p in periods}
    span = range(min(number.values()), max(number.values()) + 1)
    return {'bank_account_id': bank_account_id, 'first_period': min(periods), 'last_period': max(periods),
            'missing': [_public(r) for r in offered if r['period'] not in saved],
            'not_offered': [f'{n // 12:04d}-{n % 12 + 1:02d}' for n in span if n not in number.values()],
            'saved_but_not_listed': sorted(saved - periods),
            'note': 'Compares months only; it does not open your saved files. The current month has no statement yet.'}


def _bank_id(request, bank_account_id):
    accounts = _read(request, 'StatementAccounts', ACCOUNTS_QUERY, {}, 'bankAccounts', list)
    found = set()
    for account in accounts:
        if not isinstance(account, dict):
            raise RetagError('bank account response is incomplete')
        for row in [account, *(account.get('subAccounts') or [])]:
            if isinstance(row, dict) and str(row.get('id')) == bank_account_id and row.get('userInstitutionId') is not None:
                found.add(row['userInstitutionId'])
    if len(found) != 1:
        raise RetagError('the statement account was not found or is ambiguous')
    return found.pop()


def save_statement_pdf(request, statement_id, output_path):
    _id(statement_id, 'statement_id')

    def download():
        matches = [r for r in _statements(request) if r['statement_id'] == statement_id]
        if len(matches) != 1:
            raise RetagError('statement not found or ambiguous')
        found.update(matches[0])
        if found['external_id'] is None:
            raise RetagError('Baselane offers no document for this statement')
        bank_id = _bank_id(request, found['bank_account_id'])
        if isinstance(bank_id, str) and re.fullmatch(r'[0-9]{1,15}', bank_id):
            bank_id = int(bank_id)
        return _download_unit_pdf(request, 'statements', found['external_id'], bank_id, 'statement')

    found = {}
    written = _save_new_private_pdf(output_path, download)
    return {'statement_id': statement_id, 'bank_account_id': found['bank_account_id'], 'period': found['period'],
            'path': output_path, 'bytes_written': written, 'content_type': 'application/pdf'}
