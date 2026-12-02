# ULADIM design and implementation with Stitch

## Pilot checkpoint

The pilot starts from the existing web app at `5713c056c54155d6ae42bd837cb38c8359cc30e6`. The visual brief and the Playwright capture command are in this branch. The connected executor is Codex Cloud. The GitHub integration returned `403 Resource not accessible by integration` for the previously documented `shiny-meme-966jrwrrx677hx49j` Codespace.

Codex Cloud has the Stitch MCP entry and all three official plugins installed and enabled. Work confirmed that `list_projects` returned HTTP 200 after the Codespace restart. The connected Codex Cloud executor has no `STITCH_API_KEY` binding. Retrieve the authenticated exports in Work and attach a single ZIP with `today-mobile.html`, `today-mobile.png` (390 × 844), `today-desktop.html`, and `today-desktop.png` (1440 × 1000). Include the Stitch screen IDs or URLs and any files referenced locally by the HTML. Use synthetic data for both layouts. [Design brief](../DESIGN.md)

## Codespace setup

Bind `STITCH_API_KEY` to the environment of the Codex process using a GitHub Codespaces secret scoped to the ULADIM repository. Merge this entry into `~/.codex/config.toml` and retain the other entries.

```toml
[mcp_servers.stitch]
url = "https://stitch.googleapis.com/mcp"
env_http_headers = { "X-Goog-Api-Key" = "STITCH_API_KEY" }
startup_timeout_sec = 30
tool_timeout_sec = 300
```

```sh
codex plugin marketplace add google-labs-code/stitch-skills --ref main
codex plugin add stitch-design@stitch-skills
codex plugin add stitch-build@stitch-skills
codex plugin add stitch-utilities@stitch-skills
codex mcp get stitch
codex plugin list --marketplace stitch-skills --json
```

Start a Codex session in the environment with the secret and call Stitch `list_projects`. Resolve the ULADIM project by exact title across the available pages. Create a project named `ULADIM` if it is absent. [Official Stitch plugins](https://github.com/google-labs-code/stitch-skills) · [Codespaces secrets](https://docs.github.com/en/codespaces/managing-your-codespaces/managing-your-account-specific-secrets-for-github-codespaces)

## Today pilot

1. Generate a `MOBILE` screen at 390 × 844 and a `DESKTOP` screen at 1440 × 1000 using `DESIGN.md` and the synthetic fixture. Apply the same Stitch design system to both. Use the project and screen IDs returned by Stitch and record them with the exports.
2. Fetch each screen with `get_screen`, using its full resource `name` from `list_screens`. Retrieve the image and HTML from the returned file URLs or use `download_file` with the file resource name. Inspect the image for hierarchy, fit and localized labels. Consult the exported HTML for layout and styling.
3. Implement the layout using the current components under `backend/webassets/app/`. Keep the existing actions, translations, domain calculations, API calls, workspace switching, and appearance preferences. Check the current asset build and PWA cache version when preparing changed frontend assets for release.
4. Capture the implementation at the same viewport and data. Compare each pair side by side. Check the workspace header, first-screen task input, reading order, currencies, and spacing. Run the focused Today browser check for mobile overflow, multi-currency display, navigation, and task and finance interactions.
5. Ship the approved visual diff through the existing web release workflow. Verify the served assets and the public `/app` after deployment. Record the deployed commit before using the same design system on other screens.

## Repeatable Playwright capture

Run from the repository root with Playwright and Chromium installed. `ULADIM_CHROMIUM` optionally points to the installed executable. The empty fixture database setting selects the temporary local database.

```sh
ULADIM_WEB_TEST_DATABASE_URL= python3 -m tool.capture_today_visual --output /tmp/uladim-today
```

The capture logs in through `/app`, freezes the same date in both viewports, and saves four viewport PNGs with the commit and browser version. It checks the layout in both themes, workspace menu, event and note dialogs, finance navigation, and persistence of a quick task after completion and reload. The fixture uses a disposable SQLite database and synthetic records. [Fixture](../tool/check_web_platform.py) · [Focused mobile browser check](../tool/check_mobile_today_browser.py)
