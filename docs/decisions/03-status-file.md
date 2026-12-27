# 3. Live place: a status file in S3

**Options:** poll Lambda; WebSocket; status file in S3; CloudFront.

**Chosen:** S3 file now, CloudFront once the account is verified.

**Why:** every fan needs the same few numbers, so one file serves all of them and uses no Lambda.

**Trade-off:** the place can be a few seconds old. Two files are deliberately public; the rest of the bucket is not.
