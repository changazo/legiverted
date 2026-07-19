# Security Policy

PDF parsers process complex, potentially hostile files. Run Legiverted in a sandbox or container when processing untrusted inputs.

Report vulnerabilities privately through GitHub's security advisory mechanism for `changazo/legiverted` when available. Do not attach confidential PDFs to public issues.

Legiverted does not execute embedded JavaScript or attachments intentionally, but its parser dependencies may still encounter malformed content. Keep dependencies and system PDF/OCR tools updated.
