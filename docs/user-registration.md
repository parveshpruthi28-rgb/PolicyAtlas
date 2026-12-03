# Registration and user approvals

Users select **New here? Create an account**, enter their full name, email and
password, and confirm the email sent by Supabase. After verification and sign-in,
PolicyAtlas creates their `user_profiles` record with **pending** access. Their
name and verified email appear in the administrator's approval queue. They cannot
open a register, read policies, upload documents or use administrator APIs yet.

## Approve a user

Sign in with the existing register owner's account and select **User approvals**
in the sidebar. The default filter shows **Awaiting approval**. Check the user's
name and email and select **Approve** or **Reject**. A pending account with a
missing name must complete its profile before approval.

Approval takes effect when the user selects **Check approval**, when the automatic
30-second account check runs, or on their next sign-in. The first register request
creates their own empty private register. Existing policies are never shared.
You do not need to add each applicant to `ALLOWED_USER_IDS` or redeploy.

Use **Approved** to find an approved user and **Disable access** to block further
policy requests, including requests from an existing login session. Previously
confirmed background imports still finish. Rejected and disabled users can be
approved later. Decisions record the reviewer, time and version. Concurrent
profile or approval edits require refreshing before another decision.

## Administrator setup

This project's Render blueprint explicitly assigns approval administration to
`parveshpruthi28@gmail.com` (`e2bbb869-85ef-4fad-9958-32d2e98f15ea`) through
`ACCOUNT_ADMIN_USER_IDS`. Ashok retains ownership of the legacy register.
Apply the blueprint environment update when deploying this change; changing
only the local `.env.production` file does not update the running Render service.

By default, the account identified by `LEGACY_REGISTER_OWNER_ID` manages approvals.
If there is exactly one `ALLOWED_USER_IDS` entry and no explicit legacy owner,
that account is used. Multiple bootstrap users without an explicit owner do not
receive approval permissions automatically.

To designate different administrators, set the backend environment variable:

```dotenv
ACCOUNT_ADMIN_USER_IDS=["YOUR_SUPABASE_USER_UUID"]
```

Explicit administrators must also be in `ALLOWED_USER_IDS`. Leave
`LEGACY_REGISTER_OWNER_ID` fixed to preserve ownership of the existing register.
Account administrators cannot disable each other through the app; change their
designation in server configuration. Approval administration does not grant
access to another user's register or to administrator backup exports.

The local development account is an approval administrator. Local development
login does not create or test Supabase registrations.

## Supabase and deployment

1. Deploy the backend with migration **0015**, then deploy the frontend.
2. In Supabase **Authentication**, enable new user sign-ups and **Confirm Email**.
3. Configure the Site URL and permitted redirect URLs for your frontend. Add
   `https://policyatlas-ui.onrender.com/auth/confirm` explicitly for signup and
   resend links. Keep the email template's verification link as Supabase's
   `{{ .ConfirmationURL }}`, rather than linking directly to the Site URL. For
   local Supabase testing, include `http://127.0.0.1:5173` and use Supabase mode
   in the frontend; the ordinary development-token mode has no signup screen.
4. Configure custom SMTP so verification and password-reset emails can be sent
   to people outside the Supabase project team.
5. Confirm `LEGACY_REGISTER_OWNER_ID` or `ACCOUNT_ADMIN_USER_IDS` points to your
   existing approved account, then test registration with a separate email.

Signup callbacks return to sign-in after Supabase processes the confirmation,
clearing any browser session and cached register data. They never fall back to
an existing admin session, including when the callback code is invalid or the
PKCE verifier is missing. Users sign in with their own registered credentials
before requesting approval. Password recovery remains a separate flow.
Supabase PKCE links normally need the browser/device where signup started;
opening one elsewhere must not silently reuse a different saved account.

The backend verifies the Supabase-signed identity, then reads confirmation from
Supabase Auth before adding a new applicant. It uses the configured public
`SUPABASE_PUBLISHABLE_KEY`, falling back to the backend's existing server key.
Only name metadata is accepted from signup; approval/admin metadata is ignored.

References: [Supabase signup](https://supabase.com/docs/reference/javascript/auth-signup),
[email delivery](https://supabase.com/docs/guides/auth/auth-smtp),
[redirect URLs](https://supabase.com/docs/guides/auth/redirect-urls).

## Profiles and existing accounts

**My profile** edits name, optional mobile, optional DOB and optional agency name.
Email, passwords and email verification remain in Supabase Auth. The application
stores the verified email alongside the profile for approval review. Profile
updates cannot change status, identity or administrator permissions.

Migration 0015 keeps existing profiles active. Existing bootstrap accounts remain
approved on first login. No existing policy, workspace membership or FC Code is
changed. New profiles default to pending; passwords are never stored in this table.
All profile access uses the backend, and the table's existing browser Data API
restriction remains in place.

Whole-database and administrator scoped backups include the new profile fields.
Policy register ZIPs continue to contain policy data, excluding user accounts.
