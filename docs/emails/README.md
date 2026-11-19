# FirmFinds' account emails

The two emails Supabase sends for FirmFinds, in the site's logo and colors (2026-11-18). They live in Supabase's settings, not in the code, so a change here has to be pasted there by hand. The logo they show is `firmfinds/web/static/email-logo.png`, served from the live site, so deploy before pasting.

| Supabase template | Subject | File |
|---|---|---|
| Confirm signup | Confirm your FirmFinds account | `confirm-signup.html` |
| Reset password | Reset your FirmFinds password | `reset-password.html` |

To put them in place:

1. Supabase → the FirmFinds project → **Authentication → Emails** (Email Templates) → **Confirm signup**: set the subject above, replace the message body with the whole of `confirm-signup.html`, and save.
2. The same for **Reset password** with `reset-password.html`.
3. Check: on firmfinds.com, Sign in → "Forgot password?" with your own email; the email should show the logo, a navy "Choose a new password" button, and the link under it.

`{{ .ConfirmationURL }}` and `{{ .Email }}` are Supabase's own placeholders; keep them exactly as written. The other templates (magic link, invite, email change) aren't used: sign-in is by password.
