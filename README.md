# mymooban_pgs_sevenfive

Run **Actions -> MyMooban sync -> Run workflow** on main with write unchecked for a read-only test.
Set repository Actions secrets PGS_USER and PGS_PASSWORD for this test.

For writes, enable the Sheets API, share the target spreadsheet with a dedicated service account as Editor,
and set GOOGLE_CREDENTIALS (service account JSON) and SHEET_ID as Actions secrets.
Stop the Apps Script triggers before testing with write checked.
cron-job.org dispatches sync.yml on main at minute 44 each hour in Bangkok with write enabled.
Pause or resume the [MKT] job in cron-job.org. Keep the previous account trigger disabled.
Only trusted maintainers should have write access.

The job reads today and yesterday in Bangkok, matches column AA, and retains older rows.
It checks up to 60 outstanding details per write run. Column K opens Google Maps. Column L contains a temporary signed image URL refreshed on each run for today and yesterday. Anyone with the link can view the image until expiry. Restrict spreadsheet access. Column AD retains the authenticated detail page. Checked By and Created At remain in R and U.
Guard Name and Inspection Time stay blank when the source lacks those fields.
Do not commit credentials, screenshots or reports.
