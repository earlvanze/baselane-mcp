"""Retrieve a listed tax form through Baselane's Unit integration."""
import base64
import math
import re
import urllib.error
import urllib.request

from baselane_mcp.baselane_views import tax_forms, _read
from baselane_mcp.connector import _NoRedirect
from baselane_mcp.retag import RetagError

TOKEN_QUERY = '''query unitAPINonSensitiveToken($bankId: Float!) {
  unitAPINonSensitiveToken(bankId: $bankId) { expiresIn token }
}'''
MAX_PDF_BYTES = 5_000_000


def tax_form_pdf(request, form_id):
    if not isinstance(form_id, str) or not form_id.strip() or form_id != form_id.strip():
        raise ValueError('form_id must be a nonempty ID without surrounding whitespace')
    forms = tax_forms(request)['tax_forms']
    matches = [form for form in forms if isinstance(form, dict)
               and type(form.get('id')) in (str, int) and str(form['id']) == form_id]
    if len(matches) != 1:
        raise RetagError('tax form not found or ambiguous')
    form = matches[0]
    external_id, bank_id = form.get('externalFormId'), form.get('bankId')
    if (not isinstance(external_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', external_id)
            or type(bank_id) not in (int, float) or not math.isfinite(bank_id) or bank_id <= 0):
        raise RetagError('tax form download metadata is invalid')
    token_data = _read(request, 'unitAPINonSensitiveToken', TOKEN_QUERY, {'bankId': bank_id},
                       'unitAPINonSensitiveToken', dict)
    token = token_data.get('token')
    if not isinstance(token, str) or not token or '\r' in token or '\n' in token:
        raise RetagError('tax form authorization is unavailable')
    url = f'https://api.unit.co/tax-forms/{external_id}/pdf'
    req = urllib.request.Request(url, headers={'Accept': 'application/pdf', 'Authorization': 'Bearer ' + token})
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=30) as response:
            pdf = response.read(MAX_PDF_BYTES + 1)
    except (OSError, ValueError, urllib.error.URLError):
        raise RetagError('tax form download failed') from None
    if len(pdf) > MAX_PDF_BYTES:
        raise RetagError('tax form exceeds the 5 MB download limit')
    if not pdf.startswith(b'%PDF-'):
        raise RetagError('tax form download is not a PDF')
    return {'form_id': form_id, 'content_type': 'application/pdf',
            'pdf_base64': base64.b64encode(pdf).decode('ascii')}
