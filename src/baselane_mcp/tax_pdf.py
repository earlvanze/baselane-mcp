"""Retrieve a listed tax form through Baselane's Unit integration."""
import base64
import math
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from baselane_mcp.baselane_views import tax_forms, _read
from baselane_mcp.connector import _NoRedirect, _private_file, _state_directory
from baselane_mcp.retag import RetagError

TOKEN_QUERY = '''query unitAPINonSensitiveToken($bankId: Float!) {
  unitAPINonSensitiveToken(bankId: $bankId) { expiresIn token }
}'''
MAX_PDF_BYTES = 5_000_000
UNIT_ID = re.compile(r'[A-Za-z0-9_-]{1,128}')


def _download_tax_form(request, form_id):
    if not isinstance(form_id, str) or not form_id.strip() or form_id != form_id.strip():
        raise ValueError('form_id must be a nonempty ID without surrounding whitespace')
    forms = tax_forms(request)['tax_forms']
    matches = [form for form in forms if isinstance(form, dict)
               and type(form.get('id')) in (str, int) and str(form['id']) == form_id]
    if len(matches) != 1:
        raise RetagError('tax form not found or ambiguous')
    form = matches[0]
    return _download_unit_pdf(request, 'tax-forms', form.get('externalFormId'), form.get('bankId'), 'tax form')


def _download_unit_pdf(request, collection, external_id, bank_id, label):
    """Download one document from the fixed Unit origin; the short-lived token is never returned."""
    if (not isinstance(external_id, str) or not UNIT_ID.fullmatch(external_id)
            or type(bank_id) not in (int, float) or not math.isfinite(bank_id) or bank_id <= 0):
        raise RetagError(f'{label} download metadata is invalid')
    token_data = _read(request, 'unitAPINonSensitiveToken', TOKEN_QUERY, {'bankId': bank_id},
                       'unitAPINonSensitiveToken', dict)
    token = token_data.get('token')
    if not isinstance(token, str) or not token or '\r' in token or '\n' in token:
        raise RetagError(f'{label} authorization is unavailable')
    url = f'https://api.unit.co/{collection}/{external_id}/pdf'
    req = urllib.request.Request(url, headers={'Accept': 'application/pdf', 'Authorization': 'Bearer ' + token})
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=30) as response:
            pdf = response.read(MAX_PDF_BYTES + 1)
            declared = response.headers.get('Content-Length')
    except (OSError, ValueError, urllib.error.URLError):
        raise RetagError(f'{label} download failed') from None
    if len(pdf) > MAX_PDF_BYTES:
        raise RetagError(f'{label} exceeds the 5 MB download limit')
    # A bounded read returns early-closed responses without an error.
    if declared is not None and declared != str(len(pdf)):
        raise RetagError(f'{label} download is incomplete')
    if not pdf.startswith(b'%PDF-'):
        raise RetagError(f'{label} download is not a PDF')
    return pdf


def tax_form_pdf(request, form_id):
    pdf = _download_tax_form(request, form_id)
    return {'form_id': form_id, 'content_type': 'application/pdf',
            'pdf_base64': base64.b64encode(pdf).decode('ascii')}


def save_tax_form_pdf(request, form_id, output_path):
    written = _save_new_private_pdf(output_path, lambda: _download_tax_form(request, form_id))
    return {'form_id': form_id, 'path': output_path, 'bytes_written': written,
            'content_type': 'application/pdf'}


def _save_new_private_pdf(output_path, download):
    """Write a downloaded PDF to a new private file; never overwrite or leave a partial file."""
    if not isinstance(output_path, str) or not Path(output_path).is_absolute():
        raise ValueError('output_path must be an absolute path')
    path = Path(output_path)
    _state_directory(path.parent)
    if os.path.lexists(path):
        raise FileExistsError('output file already exists')
    pdf = download()
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        _private_file(path)
        with os.fdopen(fd, 'wb') as handle:
            fd = -1
            handle.write(pdf)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        if fd != -1:
            os.close(fd)
        try:
            path.unlink()
        except OSError:
            pass
        raise
    return len(pdf)
