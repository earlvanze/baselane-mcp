"""Guarded cash transfers between accounts inside one Baselane workspace."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
import re
from pathlib import Path
import tempfile
from typing import Any, Callable, Iterable, Iterator
import uuid
from baselane_mcp.platform_support import locked


TRANSFER_ACCOUNTS_QUERY = """
query BankAccountsActive($isConnectedAccount: Boolean, $accountStatus: BankAccountStatus, $isTransferable: Boolean) {
  bankAccounts(
    input: {isConnectedAccount: $isConnectedAccount, accountStatus: $accountStatus, isTransferable: $isTransferable}
  ) {
    accountStatus
    ...ActiveBankAccountsObj
    limits {
      ...AccountLimitObj
      __typename
    }
    subAccounts(
      input: {isConnectedAccount: $isConnectedAccount, accountStatus: $accountStatus, isTransferable: $isTransferable}
    ) {
      ...ActiveBankAccountsObj
      limits {
        ...AccountLimitObj
        __typename
      }
      __typename
    }
    __typename
  }
}

fragment ActiveBankAccountsObj on BankAccount {
  id
  transferAccountId
  availableBalance
  isExternal
  accountSubType
  institutionName
  nickName
  accountName
  accountNumber
  isBankConnected
  connectionState
  provider
  __typename
}

fragment AccountLimitObj on AccountLimits {
  dailyCreditLimit
  dailyCreditTotal
  monthlyCreditLimit
  monthlyCreditTotal
  dailyDebitLimit
  dailyDebitTotal
  monthlyDebitLimit
  monthlyDebitTotal
  __typename
}
""".strip()


CREATE_TRANSFER_MUTATION = """
mutation createTransfer($input: CreateTransferInput!) {
  createTransfer(input: $input) {
    amount
    createdAt
    expectedArrivalDate
    fromTransferAccountId
    id
    note
    status
    toTransferAccountId
    transferDate
    type
    typeName
    userId
    __typename
  }
}
""".strip()


class TransferError(RuntimeError):
    """Base exception for guarded transfer failures."""


class TransferValidationError(TransferError):
    """The requested transfer is invalid or failed a preflight check."""


class TransferStateError(TransferError):
    """A prior transfer attempt is incomplete and must be reconciled."""


class TransferAuthenticationRequired(TransferStateError):
    """Baselane reported an OTP challenge; the transfer outcome remains uncertain."""

    def __init__(
        self,
        message: str,
        *,
        bank_account_id: int | None,
        confirmation_token: str,
    ) -> None:
        super().__init__(message)
        self.bank_account_id = bank_account_id
        self.confirmation_token = confirmation_token
        self.cash_movement_may_require_reconciliation = True


class BankOtpChallenge(Exception):
    """A structured OTP challenge was returned by the transfer operation."""


def is_bank_otp_challenge(result: Any) -> bool:
    """Recognize a single structured challenge without exposing server messages."""
    if not isinstance(result, dict):
        return False
    errors = result.get("errors")
    if not isinstance(errors, list) or len(errors) != 1 or not isinstance(errors[0], dict):
        return False
    error = errors[0]
    extensions = error.get("extensions")
    return (isinstance(extensions, dict) and extensions.get("code") == "OTP_REQUIRED"
            and error.get("path") in (None, ["createTransfer"])
            and result.get("data") in (None, {"createTransfer": None}))


GraphQLRunner = Callable[[dict[str, Any]], dict[str, Any]]
MatchFinder = Callable[[dict[str, Any], dict[str, Any], date], list[str]]
AWAITING_CODE = "awaiting_bank_code"


def _receipt_status(item: dict[str, Any]) -> Any:
    """A transfer waiting for its bank code is saved as verification_failed, so older versions still block and reconcile it."""
    waiting = item.get("status") == "verification_failed" and item.get("challenge_type") == "bank_otp" and "challenged_on" in item
    return AWAITING_CODE if waiting else item.get("status")


def _parse_positive_id(value: int | str, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise TransferValidationError(f"{field} must be a positive integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise TransferValidationError(f"{field} must be a positive integer") from exc
    if parsed <= 0:
        raise TransferValidationError(f"{field} must be a positive integer")
    return parsed


def _parse_amount(value: int | float | str | Decimal) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise TransferValidationError("amount must be a valid decimal number") from exc
    if not amount.is_finite() or amount <= 0:
        raise TransferValidationError("amount must be greater than zero")
    if amount > Decimal("1e9"):
        raise TransferValidationError("amount exceeds supported precision")
    if amount.as_tuple().exponent < -2:
        raise TransferValidationError("amount may have at most two decimal places")
    return amount.quantize(Decimal("0.01"))


def _parse_transfer_date(value: str | None) -> str:
    raw = value or date.today().isoformat()
    try:
        parsed = date.fromisoformat(raw)
    except (TypeError, ValueError) as exc:
        raise TransferValidationError("transfer_date must use YYYY-MM-DD") from exc
    if parsed < date.today():
        raise TransferValidationError("transfer_date cannot be in the past")
    return parsed.isoformat()


def build_transfer_plan(
    *,
    from_transfer_account_id: int | str,
    to_transfer_account_id: int | str,
    amount: int | float | str | Decimal,
    bookkeeping_note: str,
    property_id: int | str,
    tag_id: int | str,
    transfer_date: str | None = None,
    same_day: bool = True,
    intent_id: str | None = None,
) -> dict[str, Any]:
    """Normalize a transfer request and derive its exact confirmation token."""
    if not isinstance(same_day, bool):
        raise TransferValidationError("same_day must be a boolean")
    if intent_id is not None and (not isinstance(intent_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', intent_id)):
        raise TransferValidationError("intent_id must contain 1 to 128 letters, digits, underscores or hyphens")
    if not isinstance(bookkeeping_note, str):
        raise TransferValidationError("bookkeeping_note must be a string")
    source_id = _parse_positive_id(from_transfer_account_id, "from_transfer_account_id")
    destination_id = _parse_positive_id(to_transfer_account_id, "to_transfer_account_id")
    if source_id == destination_id:
        raise TransferValidationError("source and destination transfer accounts must differ")

    normalized_amount = _parse_amount(amount)
    normalized_date = _parse_transfer_date(transfer_date)
    if same_day and normalized_date != date.today().isoformat():
        raise TransferValidationError("same_day=true requires today's transfer_date")

    note = " ".join(str(bookkeeping_note).split())
    if not note:
        raise TransferValidationError("bookkeeping_note is required")
    if len(note) > 255:
        raise TransferValidationError("bookkeeping_note must be 255 characters or fewer")

    normalized_tag_id = _parse_positive_id(tag_id, "tag_id")

    plan = {
        "from_transfer_account_id": source_id,
        "to_transfer_account_id": destination_id,
        "amount": format(normalized_amount, ".2f"),
        "bookkeeping_note": note,
        "type": "INTERNAL_TRANSFER",
        "transfer_date": normalized_date,
        "tag_id": str(normalized_tag_id),
        "property_id": str(_parse_positive_id(property_id, "property_id")),
        "same_day": bool(same_day),
    }
    if intent_id is not None:
        plan['intent_id'] = intent_id
    canonical = json.dumps(plan, sort_keys=True, separators=(",", ":"))
    plan["confirmation_token"] = "BASELANE-TRANSFER-" + hashlib.sha256(
        canonical.encode("utf-8")
    ).hexdigest()
    return plan


def _mask_account_number(value: Any) -> str | None:
    digits = "".join(character for character in str(value or "") if character.isdigit())
    return f"••••{digits[-4:]}" if digits else None


def _flatten_accounts(payload: dict[str, Any]) -> list[dict[str, Any]]:
    body = payload.get("data")
    if not isinstance(body, dict) or not isinstance(body.get("bankAccounts"), list):
        raise TransferError("Baselane returned an incomplete transferable-account response")
    parents = body["bankAccounts"]
    child_parent_ids: dict[Any, Any] = {}
    for parent in parents:
        if not isinstance(parent, dict):
            raise TransferError("Baselane returned an invalid account record")
        parent_id = parent.get("id")
        if parent.get("subAccounts") is not None and not isinstance(parent["subAccounts"], list):
            raise TransferError("Baselane returned an invalid subaccount list")
        for subaccount in parent.get("subAccounts") or []:
            if not isinstance(subaccount, dict):
                raise TransferError("Baselane returned an invalid subaccount record")
            if subaccount.get("id") is not None:
                child_id = str(subaccount["id"])
                if child_id in child_parent_ids and str(child_parent_ids[child_id]) != str(parent_id):
                    raise TransferError("Baselane returned conflicting subaccount parents")
                child_parent_ids[child_id] = parent_id

    flattened_by_key: dict[tuple[str, Any], dict[str, Any]] = {}
    order: list[tuple[str, Any]] = []
    bank_transfer_ids: dict[str, str] = {}

    def add(account: dict[str, Any], fallback_parent_id: Any) -> None:
        bank_account_id = account.get("id")
        transfer_account_id = account.get("transferAccountId")
        if bank_account_id is not None and transfer_account_id is not None:
            bank_key, transfer_key = str(bank_account_id), str(transfer_account_id)
            if bank_key in bank_transfer_ids and bank_transfer_ids[bank_key] != transfer_key:
                raise TransferError("Baselane returned conflicting transfer account identities")
            bank_transfer_ids[bank_key] = transfer_key
        if transfer_account_id is not None:
            key = ("transfer", str(transfer_account_id))
        elif bank_account_id is not None:
            key = ("bank", str(bank_account_id))
        else:
            key = ("anonymous", len(order))

        normalized = {
            **account,
            "_parent_bank_account_id": child_parent_ids.get(
                str(bank_account_id), fallback_parent_id
            ),
        }
        if key not in flattened_by_key:
            flattened_by_key[key] = normalized
            order.append(key)
            return

        # Baselane can return one subaccount both nested under its bank and as a
        # top-level row. Merge those representations, but retain the parent
        # discovered from the nested relationship for the MFA challenge.
        previous = flattened_by_key[key]
        for field in ("id", "transferAccountId", "availableBalance", "isExternal", "isBankConnected"):
            left, right = previous.get(field), normalized.get(field)
            if left is None or right is None:
                continue
            if field == "availableBalance":
                try:
                    left, right = Decimal(str(left)), Decimal(str(right))
                except InvalidOperation as exc:
                    raise TransferError("Baselane returned an invalid account balance") from exc
                if not left.is_finite() or not right.is_finite():
                    raise TransferError("Baselane returned an invalid account balance")
            elif field in ("id", "transferAccountId"):
                left, right = str(left), str(right)
            elif type(left) is not bool or type(right) is not bool:
                raise TransferError("Baselane returned invalid account status")
            if left != right:
                raise TransferError("Baselane returned conflicting account details")
        merged = {**previous, **{field: value for field, value in normalized.items() if value is not None}}
        merged["_parent_bank_account_id"] = child_parent_ids.get(
            str(bank_account_id), normalized["_parent_bank_account_id"]
        )
        flattened_by_key[key] = merged

    for parent in parents:
        if not isinstance(parent, dict):
            continue
        parent_id = parent.get("id")
        add(parent, parent_id)
        for subaccount in parent.get("subAccounts") or []:
            if isinstance(subaccount, dict):
                add(subaccount, parent_id)
    return [flattened_by_key[key] for key in order]


def _safe_account(account: dict[str, Any]) -> dict[str, Any]:
    return {
        "transfer_account_id": account.get("transferAccountId"),
        "bank_account_id": account.get("id"),
        "mfa_bank_account_id": account.get("_parent_bank_account_id"),
        "account_name": account.get("accountName"),
        "nickname": account.get("nickName"),
        "institution": account.get("institutionName"),
        "account_subtype": account.get("accountSubType"),
        "account_number": _mask_account_number(account.get("accountNumber")),
        "available_balance": account.get("availableBalance"),
        "is_external": account.get("isExternal"),
        "is_bank_connected": account.get("isBankConnected"),
        "connection_state": account.get("connectionState"),
        "eligible_for_internal_transfer": (
            account.get("isExternal") is False
            and account.get("isBankConnected") is True
            and account.get("transferAccountId") is not None
        ),
    }


def list_active_transfer_accounts(graphql_runner: GraphQLRunner) -> list[dict[str, Any]]:
    """Return eligible in-workspace accounts without routing or full account numbers."""
    response = graphql_runner(
        {
            "operationName": "BankAccountsActive",
            "variables": {
                "isConnectedAccount": True,
                "accountStatus": "Open",
            },
            "query": TRANSFER_ACCOUNTS_QUERY,
        }
    )
    if not isinstance(response, dict):
        raise TransferError("Baselane returned an invalid transferable-account response")
    if response.get("errors"):
        raise TransferError("Baselane rejected the transferable-account query")
    accounts = [
        _safe_account(account)
        for account in _flatten_accounts(response)
        if (
            account.get("transferAccountId") is not None
            and account.get("isExternal") is False
            and account.get("isBankConnected") is True
        )
    ]
    return sorted(
        accounts,
        key=lambda account: (
            str(account.get("institution") or ""),
            str(account.get("nickname") or account.get("account_name") or ""),
        ),
    )


def _load_state(path: Path) -> dict[str, Any]:
    from baselane_mcp.connector import _private_file
    if not os.path.lexists(path):
        return {"version": 1, "transfers": {}}
    try:
        _private_file(path)
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(fd, encoding='utf-8') as handle:
            payload = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise TransferStateError(f"cannot read transfer state at {path}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("transfers"), dict):
        raise TransferStateError(f"invalid transfer state at {path}")
    return payload


def _write_state(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", prefix=path.name + ".",
            dir=path.parent, delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    if os.name != 'nt':
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)


def get_transfer_state(
    *, confirmation_token: str, state_path: Path
) -> dict[str, Any]:
    """Return the durable state for one exact transfer without exposing secrets."""
    if not isinstance(confirmation_token, str) or not re.fullmatch(r"BASELANE-TRANSFER-[0-9a-f]{64}", confirmation_token):
        raise TransferValidationError("confirmation_token is invalid")
    with _state_lock(state_path):
        transfer = _load_state(state_path)["transfers"].get(confirmation_token)
    if transfer is None:
        return {
            "status": "not_found",
            "confirmation_token": confirmation_token,
            "cash_movement_may_require_reconciliation": True,
            "retry_safe": False,
            "note": "No receipt in this state directory does not establish whether a transfer occurred; independently investigate before retrying.",
        }
    status = _receipt_status(transfer)
    return {
        "status": status,
        "confirmation_token": confirmation_token,
        "cash_movement_may_require_reconciliation": status not in
        {"submitted", "reconciled_submitted", "reconciled_not_submitted"},
        "retry_safe": False,
        "resumable_after_bank_code": status == AWAITING_CODE,
        "challenge_type": transfer.get("challenge_type"),
        "mfa_bank_account_id": transfer.get("mfa_bank_account_id"),
        "plan": transfer.get("plan"),
        "receipt": transfer.get("receipt"),
        "reconciliation": transfer.get("reconciliation"),
    }


def list_transfer_states(*, state_path: Path, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """List local transfer receipts for recovery; never query or modify Baselane."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise TransferValidationError("limit must be an integer from 1 to 100")
    if type(offset) is not int or offset < 0:
        raise TransferValidationError("offset must be a nonnegative integer")
    with _state_lock(state_path):
        transfers = _load_state(state_path)["transfers"]
        if any(not isinstance(token, str) or not token.startswith("BASELANE-TRANSFER-")
               or not isinstance(item, dict) for token, item in transfers.items()):
            raise TransferStateError("invalid transfer state")
        tokens = sorted(transfers)
        page = []
        for token in tokens[offset:offset + limit]:
            item = transfers[token]
            page.append({"confirmation_token": token, "status": _receipt_status(item),
                         "plan": item.get("plan"), "receipt": item.get("receipt"),
                         "reconciliation": item.get("reconciliation")})
    return {"transfers": page, "total": len(tokens), "offset": offset,
            "truncated": offset + limit < len(tokens),
            "note": "Local records only; verify uncertain transfers and settlement in Baselane."}


def record_transfer_reconciliation(*, confirmation_token: str, outcome: str, evidence: str,
                                   confirm: bool, state_path: Path) -> dict[str, Any]:
    """Record an independent investigation without contacting Baselane."""
    if confirm is not True:
        raise TransferValidationError('explicit confirmation of this reconciliation is required')
    if not isinstance(confirmation_token, str) or not re.fullmatch(r'BASELANE-TRANSFER-[0-9a-f]{64}', confirmation_token):
        raise TransferValidationError('confirmation_token is invalid')
    if outcome not in ('verified_submitted', 'verified_not_submitted'):
        raise TransferValidationError('invalid reconciliation outcome')
    if not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 4000:
        raise TransferValidationError('evidence must be a nonempty string of at most 4000 characters')
    with _state_lock(state_path):
        state = _load_state(state_path)
        item = state['transfers'].get(confirmation_token)
        if not isinstance(item, dict) or item.get('status') not in ('submitting', 'verification_failed'):
            raise TransferStateError('matching uncertain transfer receipt not found')
        from datetime import datetime, timezone
        item['reconciliation'] = {'outcome': outcome, 'evidence': evidence.strip(),
                                  'recorded_at': datetime.now(timezone.utc).isoformat()}
        item['status'] = 'reconciled_submitted' if outcome == 'verified_submitted' else 'reconciled_not_submitted'
        _write_state(state_path, state)
    return {'confirmation_token': confirmation_token, 'status': item['status'],
            'reconciliation': item['reconciliation'],
            'note': 'This is a user assertion, not independent verification. The original plan remains closed.'}


@contextmanager
def _state_lock(path: Path) -> Iterator[None]:
    from baselane_mcp.connector import _private_file, _state_directory
    lock_path = path.with_suffix(path.suffix + ".lock")
    _state_directory(lock_path.parent)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        _private_file(lock_path)
        with locked(fd):
            yield
    finally:
        os.close(fd)


def _account_by_transfer_id(
    accounts: list[dict[str, Any]], transfer_account_id: int
) -> dict[str, Any] | None:
    match = None
    for account in accounts:
        try:
            candidate = _parse_positive_id(account.get("transfer_account_id"), "transfer account ID")
        except TransferValidationError as exc:
            raise TransferError("Baselane returned an invalid transfer account ID") from exc
        if candidate == transfer_account_id:
            if match is not None:
                raise TransferError("Baselane returned ambiguous transfer account IDs")
            match = account
    return match


def check_transfer_eligibility(plan: dict[str, Any], graphql_runner: GraphQLRunner, *, require_funds: bool = True) -> dict[str, Any]:
    """Check current account eligibility and funding without submitting a transfer."""
    accounts = list_active_transfer_accounts(graphql_runner)
    source = _account_by_transfer_id(
        accounts, plan["from_transfer_account_id"]
    )
    destination = _account_by_transfer_id(
        accounts, plan["to_transfer_account_id"]
    )
    if source is None:
        raise TransferValidationError(
            "source is not an eligible internal Baselane workspace account"
        )
    if destination is None:
        raise TransferValidationError(
            "destination is not an eligible internal Baselane workspace account"
        )
    if source.get("is_external") is not False:
        raise TransferValidationError(
            "source must be an internal account in this Baselane workspace"
        )
    if destination.get("is_external") is not False:
        raise TransferValidationError(
            "destination must be an internal account in this Baselane workspace"
        )
    if source.get("is_bank_connected") is not True:
        raise TransferValidationError(
            "source must be a connected Baselane workspace account"
        )
    if destination.get("is_bank_connected") is not True:
        raise TransferValidationError(
            "destination must be a connected Baselane workspace account"
        )

    try:
        available = Decimal(str(source.get("available_balance")))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise TransferValidationError(
            "source account available balance could not be verified"
        ) from exc
    amount = Decimal(plan["amount"])
    if not available.is_finite() or (require_funds and available < amount):
        raise TransferValidationError(
            f"insufficient available balance: {format(available, '.2f')} available"
        )

    return {"source": source, "destination": destination, "available_balance": format(available, ".2f")}


def _safe_transfer_receipt(transfer: dict[str, Any]) -> dict[str, Any]:
    return {
        "transfer_id": transfer.get("id"),
        "status": transfer.get("status"),
        "amount": transfer.get("amount"),
        "created_at": transfer.get("createdAt"),
        "transfer_date": transfer.get("transferDate"),
        "expected_arrival_date": transfer.get("expectedArrivalDate"),
        "from_transfer_account_id": transfer.get("fromTransferAccountId"),
        "to_transfer_account_id": transfer.get("toTransferAccountId"),
        "type": transfer.get("type"),
        "type_name": transfer.get("typeName"),
    }


def execute_transfer(
    *,
    plan: dict[str, Any],
    confirmation_token: str,
    graphql_runner: GraphQLRunner,
    state_path: Path,
    find_matches: MatchFinder | None = None,
    separate_ids: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Preflight and submit one exactly confirmed Baselane internal transfer.

    With find_matches, resume a transfer that stopped for a bank code instead of starting a new one.
    """
    expected_token = plan.get("confirmation_token")
    checked = build_transfer_plan(from_transfer_account_id=plan.get("from_transfer_account_id"), to_transfer_account_id=plan.get("to_transfer_account_id"), amount=plan.get("amount"), bookkeeping_note=plan.get("bookkeeping_note"), property_id=plan.get("property_id"), tag_id=plan.get("tag_id"), transfer_date=plan.get("transfer_date"), same_day=plan.get("same_day"), intent_id=plan.get('intent_id'))
    if checked != plan:
        raise TransferValidationError("transfer plan does not match its confirmation token")
    if not confirmation_token or confirmation_token != expected_token:
        raise TransferValidationError(
            "confirmation_token does not match this exact transfer preview"
        )

    with _state_lock(state_path):
        state = _load_state(state_path)
        prior = state["transfers"].get(expected_token)
        if prior and prior.get("status") == "submitted":
            return {
                "status": "already_submitted",
                "idempotent": True,
                "receipt": prior.get("receipt"),
            }
        if prior and prior.get("status") in ("reconciled_not_submitted", "reconciled_submitted"):
            raise TransferStateError(
                "this exact transfer plan was reconciled and is permanently closed"
            )
        resuming = find_matches is not None
        waiting = isinstance(prior, dict) and _receipt_status(prior) == AWAITING_CODE
        if waiting and not resuming:
            raise TransferStateError("this transfer is waiting for a bank code; resume it instead of submitting it again")
        if prior and not waiting and prior.get("status") in {"submitting", "verification_failed"}:
            raise TransferStateError(
                "a prior submission may have moved cash; reconcile it before retrying"
            )
        if resuming and (not waiting or prior.get("plan") != plan):
            raise TransferStateError("no matching transfer is waiting for a bank code")
        if prior is not None and not waiting:
            raise TransferStateError("unrecognized transfer state; reconcile before retrying")

        def action_fields(value):
            return {key: val for key, val in value.items() if key not in ('confirmation_token', 'intent_id')}
        for token, item in state['transfers'].items():
            if not isinstance(item, dict):
                raise TransferStateError('invalid transfer state')
            status = item.get('status')
            if token == expected_token:
                continue  # the transfer being resumed
            if status not in ('submitting', 'verification_failed', 'submitted',
                              'reconciled_not_submitted', 'reconciled_submitted'):
                raise TransferStateError('unrecognized transfer state; reconcile before submitting')
            if status in ('submitting', 'verification_failed'):
                previous = item.get('plan')
                required = {'from_transfer_account_id', 'to_transfer_account_id', 'amount',
                            'bookkeeping_note', 'type', 'transfer_date', 'tag_id', 'property_id',
                            'same_day', 'confirmation_token'}
                if (not isinstance(previous, dict) or set(previous) - (required | {'intent_id'})
                        or not required.issubset(previous) or previous['confirmation_token'] != token):
                    raise TransferStateError('unresolved transfer has an invalid plan')
                try:
                    canonical = json.dumps({k: v for k, v in previous.items() if k != 'confirmation_token'},
                                           sort_keys=True, separators=(',', ':'), allow_nan=False)
                    digest = 'BASELANE-TRANSFER-' + hashlib.sha256(canonical.encode('utf-8')).hexdigest()
                except (TypeError, ValueError, UnicodeError) as exc:
                    raise TransferStateError('unresolved transfer has an invalid plan') from exc
                if token != digest:
                    raise TransferStateError('unresolved transfer has an invalid plan')
                if action_fields(previous) == action_fields(plan):
                    raise TransferStateError('an identical transfer has an unresolved receipt; reconcile before further action')

        challenged_on = prior["challenged_on"] if resuming else date.today().isoformat()
        if resuming:
            # Look for a match before judging the balance: a transfer that went through may have used it up.
            eligibility = check_transfer_eligibility(plan, graphql_runner, require_funds=False)
            try:
                matches = find_matches(plan, eligibility, date.fromisoformat(challenged_on))
            except Exception as exc:
                raise TransferStateError("could not check Baselane for a matching transfer; nothing was sent") from exc
            unexplained = sorted(set(matches) - separate_ids)
            if unexplained:
                return {"status": "possible_match_found", "confirmation_token": expected_token, "matching_ids": unexplained}

        eligibility = check_transfer_eligibility(plan, graphql_runner)
        source, destination = eligibility["source"], eligibility["destination"]
        amount = Decimal(plan["amount"])
        if resuming:
            _require_current_date(plan)  # the checks above may have run past midnight

        state["transfers"][expected_token] = {
            "status": "submitting",
            "plan": plan,
        }
        _write_state(state_path, state)

        variables = {
            "input": {
                "fromTransferAccountId": plan["from_transfer_account_id"],
                "toTransferAccountId": plan["to_transfer_account_id"],
                "amount": float(amount),
                "bookKeepingNote": plan["bookkeeping_note"],
                "type": plan["type"],
                "transferDate": plan["transfer_date"],
                "tagId": plan["tag_id"],
                "propertyId": plan["property_id"],
                "sameDay": plan["same_day"],
            }
        }
        try:
            response = graphql_runner(
                {
                    "operationName": "createTransfer",
                    "requestHeaders": {
                        "x-idempotency-key": str(
                            uuid.uuid5(uuid.NAMESPACE_URL, expected_token)
                        )
                    },
                    "variables": variables,
                    "query": CREATE_TRANSFER_MUTATION,
                }
            )
            if is_bank_otp_challenge(response):
                raise BankOtpChallenge()
        except BankOtpChallenge as exc:
            state["transfers"][expected_token] = {
                "status": "verification_failed", "plan": plan, "challenge_type": "bank_otp",
                "mfa_bank_account_id": source.get("mfa_bank_account_id"), "challenged_on": challenged_on,
            }
            _write_state(state_path, state)
            raise TransferAuthenticationRequired(
                "Baselane requires a bank code; complete it in Baselane, then resume this transfer",
                bank_account_id=source.get("mfa_bank_account_id"), confirmation_token=expected_token,
            ) from exc
        except Exception as exc:
            # Every ambiguous outcome is a hard stop.
            state["transfers"][expected_token] = {"status": "verification_failed", "plan": plan}
            _write_state(state_path, state)
            raise TransferStateError("transfer outcome unknown; reconcile before retrying") from exc

        if response.get("errors"):
            raise TransferStateError("Baselane returned errors; reconcile before retrying")
        transfer = (response.get("data") or {}).get("createTransfer")
        if not isinstance(transfer, dict):
            raise TransferStateError(
                "Baselane did not return a transfer receipt; reconcile before retrying"
            )
        receipt = _safe_transfer_receipt(transfer)
        verified = (
            str(receipt.get("from_transfer_account_id"))
            == str(plan["from_transfer_account_id"])
            and str(receipt.get("to_transfer_account_id"))
            == str(plan["to_transfer_account_id"])
            and _parse_amount(receipt.get("amount")) == amount
            and receipt.get("type") == "INTERNAL_TRANSFER"
            and receipt.get("transfer_date") == plan["transfer_date"]
            and bool(receipt.get("transfer_id"))
        )
        if not verified:
            state["transfers"][expected_token] = {
                "status": "verification_failed",
                "plan": plan,
                "receipt": receipt,
            }
            _write_state(state_path, state)
            raise TransferStateError(
                "Baselane receipt did not match the requested transfer; reconcile before retrying"
            )

        state["transfers"][expected_token] = {
            "status": "submitted",
            "plan": plan,
            "receipt": receipt,
        }
        _write_state(state_path, state)
        return {
            "status": "submitted",
            "idempotent": False,
            "source": source,
            "destination": destination,
            "receipt": receipt,
        }


def _require_current_date(plan: dict[str, Any]) -> None:
    if str(plan.get("transfer_date")) < date.today().isoformat():
        raise TransferStateError("this transfer's date has passed; check Baselane, record the outcome, then prepare a new transfer")


def resume_transfer(*, confirmation_token: str, graphql_runner: GraphQLRunner, state_path: Path,
                    find_matches: MatchFinder, separate_ids: Iterable[str] = ()) -> dict[str, Any]:
    """Send a transfer again after its bank code was completed, unless Baselane may already have it."""
    saved = get_transfer_state(confirmation_token=confirmation_token, state_path=state_path)
    plan = saved.get("plan")
    if saved["status"] != AWAITING_CODE or not isinstance(plan, dict):
        raise TransferStateError("no matching transfer is waiting for a bank code")
    _require_current_date(plan)
    return execute_transfer(plan=plan, confirmation_token=confirmation_token, graphql_runner=graphql_runner,
                            state_path=state_path, find_matches=find_matches, separate_ids=frozenset(separate_ids))
