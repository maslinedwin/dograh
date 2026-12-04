# Nowah text messages

Build the UI with the upstream Dockerfile. The Text Messages page calls the
same-origin `/sms-api/` service. On the Nowah host, Caddy proxies that prefix
to port 18103 and forwards other requests as before. Add the service in
`sms.compose.yaml` to the Dograh Compose project; it uses the existing
network to verify Dograh login and organization membership.

The host provides `sms.env` with `NOWAH_SMS_NUMBER`, `NOWAH_SMS_ORG`,
`NOWAH_SMS_PROFILE`, and `NOWAH_SMS_OUTBOUND`. The provider JSON contains
the Telnyx `api_key` and `webhook_public_key`. Mount it read-only and
give the Dograh container user access. Keep both files out of Git.
The text history lives in `sms-data/inbox.sqlite3`.

In Telnyx, assign the number a messaging profile pointing to
`https://calls.nowah.xyz/sms-api/telnyx`. After Telnyx confirms the number is
assigned to an approved 10DLC campaign, set `NOWAH_SMS_OUTBOUND=true`
and recreate the sms service. Send a test text to an opted-in team phone and
check the delivery status in Text Messages.
