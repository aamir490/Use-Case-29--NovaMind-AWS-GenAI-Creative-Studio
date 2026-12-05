# Test foundation

Backend contract tests live under `backend/tests/` and use the standard library so they can be run without live AWS access.

Planned additions:

- Provider contract tests with mock Cloudflare responses.
- API Gateway/Cognito integration tests in a disposable dev environment.
- S3 upload policy and object-ownership tests.
- SQS retry/DLQ tests.
- Frontend component and browser tests.
- Accessibility, visual regression, load, and quota-abuse tests.
