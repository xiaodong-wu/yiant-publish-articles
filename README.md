# Yiant Publish Articles

A Codex skill that turns one keyword from Yiant’s Google Sheets queue into an English B2B article for the [Yiant blog](https://www.yianttech.com/blog/). It checks product claims against the catalog, prepares WebP images, and verifies the published page on desktop and mobile before recording success in the sheet.

> [!WARNING]
> **Start with `$yiant-publish-articles check`.** Sending the skill name by itself or accepting the default prompt requests a live publication on `www.yianttech.com`.

## Choose a mode

Enter one of these prompts in **Codex chat**. Each run handles at most one pending row.

| Prompt | What happens | Changes to the site or sheet |
| --- | --- | --- |
| `$yiant-publish-articles check` | Checks the sheet headers, first pending row, product page, blog listing, and publishing endpoint. | None |
| `$yiant-publish-articles dry-run` | Researches the topic, creates the article and images, and validates the local upload package. Image generation may use credits. | None |
| `$yiant-publish-articles run once` | Claims the first pending row, prepares the article, submits it once, and verifies the result. | Publishes to the live site and updates the claimed row |

## Install from GitHub

Use a GitHub account with access to this repository, a POSIX shell, Git, and Python 3.9 or later. The publishing helper requires absolute Unix paths and a terminal with hidden input.

```bash
skills_dir="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$skills_dir"
git clone https://github.com/xiaodong-wu/yiant-publish-articles.git "$skills_dir/yiant-publish-articles"
```

After the clone succeeds, install the [Python dependencies](requirements.txt) in the same environment Codex uses. Check that Pillow supports WebP.

```bash
cd "$skills_dir/yiant-publish-articles"
python3 -m pip install -r requirements.txt
python3 -c 'from PIL import features; print("WebP available:", features.check("webp"))'
```

Confirm that the check prints `WebP available: True`. If the skill directory already exists, review the installed copy before replacing it.

### Connect Codex

1. Connect Google Drive in Codex with an account authorized to access Yiant’s designated workbook. Live publishing also requires permission to edit the sheet and publish to the site.
2. For article production, enable web search, browser rendering, image generation, and image inspection. The [Sheets helper](scripts/yiant_sheet.js) runs inside Codex and uses its connected tools.
3. Open a writable project folder in a new Codex session. Use the same folder for future runs so Codex can check local publication and image history.
4. Enter the following prompt in Codex and confirm that the reported row and keyword match the job you expect.

```text
$yiant-publish-articles check
```

A dry run leaves the row unclaimed. A later live run selects the first pending row again, so the selection can change if someone updates the queue.

## How a live run works

The [configuration](scripts/yiant_config.py) targets the visible `www.yianttech.com` tab with sheet ID `0`. Keep the original headers in row 1.

| Columns | Purpose |
| --- | --- |
| A–D | Core keyword, target markets, target customers, and related product URL |
| E | Publishing key for the selected row. The live workflow reads it only when the hidden input prompt is ready. |
| F–H | Publication status, timestamp in Asia/Shanghai, and public article URL |

**Run one publisher at a time.** The skill checks ownership before it writes, but the sheet does not provide an atomic lock. The skill skips rows with an existing status and stops if the first pending row is incomplete or has conflicting publication evidence.

The article includes a responsive table, FAQs, a cover image, and four or five body images with alt text. Codex validates the draft and checks the upload files against their recorded hashes. After submission, it checks the article, images, blog thumbnail, and rendered styles at both viewport sizes. If verification fails, it waits 30 seconds and repeats the checks once. Only a run that passes both HTTP and browser checks can mark the row as published. The skill reads back each sheet update.

## Recover an interrupted run

Look in `yiant-article-runs/<run-id>/` inside the project folder. Start with `manifest.json`, then inspect the corresponding `row-<number>/` directory.

| Evidence | Next step |
| --- | --- |
| `validation.json` reports errors | Correct the draft or assets and validate them again. |
| `post-started` exists without a confirmed receipt | Check the exact title on the blog and reconcile the sheet before considering another submission. Keep the marker in place. |
| `api-result.json` contains a URL but verification or writeback failed | Check that URL and the original row. Repair the record without reposting the article. |

Keep publishing keys out of chat, command arguments, logs, and Git. Restrict workbook access to authorized operators.

## Local tests

Run these commands from the repository root with the Python dependencies and a recent version of Node.js installed. The publishing tests use local fixtures and the Sheets tests simulate connector calls.

```bash
python3 -m unittest discover -s tests -p 'test_*.py'
node --test tests/yiant_sheet.test.js
```

## Reference

- [Skill instructions (Chinese)](SKILL.md) and [publishing workflow](references/publishing.md)
- [Article production](references/production.md), [editorial standards](references/content-spec.md), and [product research](references/product-discovery.md)
- [Image selection](references/image-selection.md) and [site theme verification](references/site-theme.md)
- [Publishing API contract](references/api-contract.md)
