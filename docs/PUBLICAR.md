# Publishing to TikTok and Instagram (optional)

RoundReel **does not need any API credentials** to work or to publish from your PC with **Open TikTok Studio (PC)**. This guide is only for direct automatic posting or Instagram Reels via the Graph API.

The easiest way to configure credentials is inside RoundReel: click the **key icon** in the top bar (**Accounts & AI**) and use the TikTok, Instagram and AI sections. Secrets are stored only on your PC in `data\secrets\` (or `%LOCALAPPDATA%\RoundReel\data\secrets` when using the `.exe`). The CLI commands below do the same thing for source installs.

*Versión en español: [`PUBLICAR.es.md`](PUBLICAR.es.md).*

---

## TikTok

### Option A: TikTok Studio on PC (recommended, no API)

1. Log in to [tiktok.com](https://www.tiktok.com) in your browser.
2. In RoundReel select a clip → **Upload to TikTok** → **Open TikTok Studio (PC)**.
3. RoundReel copies the title, opens TikTok Studio and reveals the MP4 in Explorer: drag it into the page, paste the title with `Ctrl+V` and publish.

### Option B: Content Posting API (advanced)

1. Create an app at [developers.tiktok.com](https://developers.tiktok.com) with **Login Kit** and **Content Posting API**.
2. Add a Redirect URI (for example `https://localhost/callback`) and request the scopes `user.info.basic`, `video.upload` and `video.publish`.
3. In RoundReel open **Accounts & AI → TikTok API (optional)**, enter the Client Key, Client Secret and the same Redirect URI, choose the posting mode and click **Connect TikTok**:
   - Log in to TikTok in the browser window that opens, authorize the app.
   - The browser redirects to your Redirect URI (it may show an error page — normal). Copy the full URL from the address bar and paste it into the modal → **Finish connection**.
   - **Inbox mode** (`Send to TikTok inbox drafts`): works without TikTok audit; the clip goes to your TikTok inbox and you confirm it in the app.
   - **Direct mode** (`Direct post`): requires an audited app; publishes straight to your profile.

From the command line (source install) the same connection is also available:

```powershell
python -m clipper auth tiktok --client-key TU_CLIENT_KEY --client-secret TU_CLIENT_SECRET --redirect-uri https://localhost/callback
```

---

## Instagram (Graph API, advanced)

Requirements:

1. Instagram **Creator/Business** account linked to a Facebook Page.
2. A Meta app at [developers.facebook.com](https://developers.facebook.com) with the Instagram API product and permissions `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`, `business_management`.
3. A user access token generated in Graph API Explorer with those permissions.

Then either:

- In RoundReel open **Accounts & AI → Instagram Graph API (optional)**, fill in the Meta App ID, App Secret, user access token and (optional) Page ID, and click **Connect Instagram**; or
- From the source CLI:

```powershell
python -m clipper auth instagram --app-id TU_APP_ID --app-secret TU_APP_SECRET --token TU_TOKEN
```

RoundReel exchanges the short-lived token for a long-lived one (~60 days) and finds the Page linked to your professional Instagram account. The app refreshes it automatically while you use it.

> Note: if you only have the `.exe` (no Python), the Instagram API is configured through the in-app **Accounts & AI** modal. TikTok Studio on PC remains the zero-credential option for TikTok.
