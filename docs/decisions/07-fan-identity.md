# 7. Fan identity: a secret key in the browser

**Options:** email code; Cognito accounts; token signed by the server; random secret whose fingerprint is the fan ID.

**Chosen:** random secret. The server stores only its fingerprint and checks the secret at purchase.

**Why:** same protection as a signed token without a Lambda call before joining, and no personal data.

**Trade-off:** one person can join from several browsers. A real sale would need a verified college ID or phone number.
