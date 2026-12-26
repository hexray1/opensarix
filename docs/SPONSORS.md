# Sponsors — current status and the real setup path

## Sachha haal (current truth)

**OpenSarix does not have an active GitHub Sponsors account yet, and there
is no live donation link for this project today.**

That is why this repository intentionally has **no `.github/FUNDING.yml`**
and no Sponsor button right now:

- A `FUNDING.yml` with no valid handle — empty, comment-only, or holding a
  placeholder — is an invalid funding configuration on GitHub. It does not
  create a working Sponsor button; it only makes the repository look broken.
- Guessing a handle is worse: a wrong username could send someone's money
  to a different person. A GitHub username existing is **not** the same as
  that account having an approved, live GitHub Sponsors profile.
- The prepared template is kept at
  [`FUNDING.yml.example`](FUNDING.yml.example) in this `docs/` folder,
  where it cannot be mistaken for a live configuration.

Until sponsorship is really set up, the honest ways to support OpenSarix
are the ones that exist today: use it, file a reproducible issue, improve
the docs, or send a patch — see [SUPPORT.md](../SUPPORT.md) and
[CONTRIBUTING.md](../CONTRIBUTING.md). If any page or person claims an
OpenSarix donation link exists before this document says so, it is not
official.

## Setup kadam — maintainer (Sir) ke liye

These steps are for the maintainer's own account. Bank, tax, and identity
details belong only inside GitHub/Stripe's own forms — **never** in this
repository, an issue, or a chat message.

1. **Decide the account first.** Personal account or organization — the
   Sponsors profile, bank/tax details, and the handle that later goes into
   `FUNDING.yml` must all belong to that same account.
2. **Enable two-factor authentication (2FA)** on that GitHub account.
   GitHub requires 2FA before an account can become a sponsored developer.
3. **Apply:** go to GitHub Sponsors and choose **Get sponsored**, then
   complete the contact information prompts.
4. **Choose the payout route carefully:** bank account or fiscal host.
   A fiscal host can only be set up at sign-up time; switching to one
   later means contacting GitHub Support. If payouts go to a bank account,
   the region of residence and the region of the bank account must match,
   and the region must be on GitHub's supported-regions list (India was
   listed as supported when this was checked — re-verify the list at
   sign-up, because it can change).
5. **Complete payout and tax information** in the Sponsors dashboard:
   the Stripe Connect account for bank payouts (identity details such as
   name and date of birth are hard to correct after submission, so check
   them before submitting) and the tax form — W-9 for U.S. taxpayers,
   W-8BEN for a non-U.S. individual (W-8BEN-E for a company). GitHub's tax
   guidance notes that a resident of India can use their PAN as the tax
   identification number on the form.
6. **Write the profile honestly:** a short bio, an introduction saying
   what sponsorship money will actually fund, and featured work (up to six
   repositories — this one belongs there once the profile is real).
7. **Tiers are optional.** GitHub allows up to 10 one-time and 10 monthly
   tiers, maximum US$12,000/month. A published tier's price cannot be
   edited later — it must be retired and replaced — so set prices
   deliberately, and promise only rewards that will really be delivered.
8. **Request approval** from the Sponsors dashboard. GitHub's review may
   take a few days. Only after approval does the Sponsors profile go live
   automatically. **Nothing in this repository changes before that
   approval exists.**

## Button kab dikhega (when the Sponsor button appears)

The Sponsor button appears on the repository only when **all three** are
true at the same time:

1. The Sponsors profile is **approved and live** (steps above complete).
2. A valid `.github/FUNDING.yml` exists **on the default branch**, naming
   the approved account — username only, no URL, no placeholder:

   ```yaml
   github: <approved-sponsors-username>
   ```

   Start from [`FUNDING.yml.example`](FUNDING.yml.example), replace the
   TODO with the real approved username, and save it as
   `.github/FUNDING.yml`. Other platforms (`patreon:`, `ko_fi:`,
   `open_collective:`, `custom:`) may be added **only** if those accounts
   really exist; `custom:` links must be complete `https://` URLs.
3. Sponsorships are enabled for the repository: **Settings → General →
   Features → Sponsorships**, then **Set up sponsor button**.

If any one of the three is missing, there is no working button — a
`FUNDING.yml` file by itself does not create a Sponsors account, approval,
or a payout route.

After all three are in place, verify before announcing anything: open the
repository's main page, confirm the Sponsor button is visible, click it,
and confirm it opens the correct approved profile with the correct tiers.
Only then should this document and the README be updated to say
sponsorship is live. No test payment should be made without the
maintainer's explicit approval.

## Official references

- Setting up GitHub Sponsors for your personal account:
  <https://docs.github.com/en/sponsors/receiving-sponsorships-through-github-sponsors/setting-up-github-sponsors-for-your-personal-account>
- Displaying a sponsor button in your repository:
  <https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/displaying-a-sponsor-button-in-your-repository>
- Tax information for GitHub Sponsors:
  <https://docs.github.com/en/sponsors/receiving-sponsorships-through-github-sponsors/tax-information-for-github-sponsors>
- About GitHub Sponsors for open source contributors (eligibility and
  supported regions):
  <https://docs.github.com/en/sponsors/receiving-sponsorships-through-github-sponsors/about-github-sponsors-for-open-source-contributors>
