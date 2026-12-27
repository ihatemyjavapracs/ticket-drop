# 10. Hosting and deployment: GitHub Pages and keyless sign-in

**Options:** S3 with CloudFront; Amplify; GitHub Pages.

**Chosen:** GitHub Pages, with GitHub Actions signing in to AWS through OIDC.

**Why:** the demo link works even when AWS is torn down, and no AWS key is ever stored.

**Trade-off:** the site and API are on different addresses, so browser access rules (CORS) need care.
