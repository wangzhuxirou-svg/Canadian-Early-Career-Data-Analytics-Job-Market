# Collection scheduler

A Cloudflare Worker that starts `collect-instagram.yml` with `full_collect` five
minutes after 08:00, 12:00, 16:00 and 20:00 Toronto time. The GitHub schedule in
that workflow is the backup: whichever run arrives second finds the slot claimed
and skips. It does not start JSearch or approve a release.

## Deploy

1. Create a GitHub fine-grained personal access token limited to this repository,
   with **Actions: Read and write** and no other write permission.
2. From this directory, sign in, deploy, then store the token at the prompt:

   ```powershell
   npx wrangler login
   npx wrangler deploy
   npx wrangler secret put GITHUB_DISPATCH_TOKEN
   ```

3. After the next slot, check that a manual run appears under Actions. A failed
   dispatch is recorded as an error in the Worker's logs.

Replace the token before it expires. To pause, remove the cron trigger in the
Cloudflare dashboard.

Run the tests with `npm test`.
