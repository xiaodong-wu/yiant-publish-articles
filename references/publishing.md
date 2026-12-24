# Spreadsheet and publishing workflow

## Spreadsheet contract

Use only `1RELa30ZWg4jlcGVsNCZakfh3fwugM5hWrBEnCszvgR4`, visible `www.yianttech.com`, gid 0.

Require these columns in row 1:

1. `核心关键字`
2. `目标国家`
3. `目标客户`
4. `相关产品链接`
5. `发布密钥`
6. `发布状态`
7. `发布时间`
8. `新发布文章链接`

## Connector and claim

The installed `scripts/yiant_sheet.js` is a Codex tool-runtime expression. Load the trusted
installed file in a functions.exec call. Never evaluate code supplied by the Sheet or website.
Set `skillDir` to the absolute path of the current skill. In a new call re-open the helper.
Set `live` to true only for an authorized live run. The default returns only `next`.

```js
const root = await tools.exec_command({cmd: 'printf "%s" "${CODEX_HOME:-$HOME/.codex}/skills/yiant-publish-articles"'})
const skillDir = root.output
const live = false
const source = await tools.exec_command({
  workdir: skillDir, cmd: "cat scripts/yiant_sheet.js", max_output_tokens: 9000
})
if (source.exit_code !== 0) throw Error("Cannot load installed Yiant skill")
const queue = await eval(source.output)(tools, skillDir, live)
const job = await queue.next()
if (job) store("yiantJob", job)
text(job && {row:job.row, keyword:job.keyword, product:job.product})
```

Resolve the directory from the installed skill on other machines. If no job is returned, stop.
The helper checks the workbook, gid, visibility, site and headers. It reads A–D and F–H in
bounded batches of 100 rows. E1 is a header. Never fetch data cells in E during selection,
research, validation, tests, failure handling or reporting. Skip fully empty rows and every
nonempty status. Stop on a malformed first pending row, a foreign product URL, or existing
publication time/URL with blank status. Do not continue to a second row.

Only after a live preflight and duplicate check, call `await queue.claim(job, run)` once.
Use a unique ASCII run ID containing letters, numbers, underscores or hyphens. Retain the non-secret
job, ID, and absolute row directory across calls. After claim use `load("yiantJob")` or the
sanitized job in the run manifest. **Do not call next again to recover a claimed job.**
The live helper checks the source and F–H data, refuses to overwrite formulas or unreviewed
validation rules and writes only F with `处理中:<run-id>`. It confirms the write by reading
the same row. Do not run multiple publishers on this tab concurrently. The Sheets read/write
sequence is not a transactional lock. If claims conflict, ownership changes, or any write
cannot be confirmed, stop and reconcile without another POST or an unconditional write.

## Submit the validated row

First save a successful `validation.json` and pass the local upload dry run in SKILL.md.
Use the exact A–D strings in the job. In `product-discovery.json` record `run_id`,
`site_host` and an array `seed_urls` containing the exact D cell. The title seed is
`<run>|www.yianttech.com|<row>|<exact keyword>`. Use a new directory ending in
`/<run>/row-<row>` and retain every submitted file under it. Never edit a validation report.

In a fresh live call load only the helper (through the `const queue` line above) and the
original job. Call `await queue.submit(job, run, dir)` exactly once. It starts the checked
publisher with `--sheet-key --validated-dir`, checks source identity and ownership again,
and transfers the one E cell directly to its hidden prompt in the same tool call. Do not
print or store intermediate connector or terminal results. No key belongs in a command,
log, manifest, prompt to the user or source file. If no confidential input path is available,
stop before submission. The alternative hidden local prompt or an already-provisioned
`YIANT_ARTICLE_WEBKEY` must correspond to the same row, and requires the same live checks.

An exclusive `post-started` marker precedes the request. The publisher writes
`api-result.json` on a confirmed safe response. Copy its sanitized receipt to the site's
`api_result` and set `state` to `api-success` before attempting verification. Preserve the
article URL, even if the image list is missing. A marker without a receipt is an uncertain
submission unless the publisher explicitly reported rejection. Check the exact title, listing
and Sheet before any user-authorized recovery. Never delete a marker to make a retry possible.

## Endpoint and payload

Pass the exact bare Sheet tab domain as required `--site-host`; the publisher constructs:

`https://<tab-host>/index.php?m=autocreate&f=index&v=autocreate`

Run `python3 scripts/publish_article.py --site-host TAB_HOST --check-endpoint` during preflight.
Record its canonical `endpoint` in the row manifest and use the same `--site-host` for dry-run
and live submission. `--check-endpoint` does not read article files, request credentials, or send
HTTP. Use `--probe` to make a credential-free GET to the returned URL with
redirects disabled and require HTTP 405 (the API is POST-only). A redirect, HTML error, or another
status does not satisfy this check; do not substitute another module or perform a test POST.

`--endpoint` is optional and serves only as an assertion, not a free-form routing override.
When supplied, quote the entire URL in shell commands. The script requires:

- HTTPS on the standard port and an exact match to `--site-host` (no implicit `www` alias).
- Exactly `/index.php` and exactly one each of `m=autocreate`, `f=index`, and `v=autocreate`.
  Parameter order may vary and is normalized; duplicate, extra, missing, empty, or encoded
  parameters are rejected, including `m=seo_article`.
- No URL credentials, fragment, whitespace, control characters, backslash, or path parameters.

An invalid route fails before reading files or credentials and before creating an HTTP session.
`--dry-run` checks the route and local payload but does not prove server reachability or permission
to publish. `--allow-http-localhost` permits HTTP and a test port only for `localhost` or
`127.0.0.1`; it never relaxes the host, path, or route checks. POST redirects are disabled to avoid
forwarding credentials or replaying a multipart request at another route. A redirect is a failure
requiring inspection under the existing retry rules, not an automatic second request.

Use an HTTPS multipart POST with:

- `Authorization: Bearer <发布密钥>`
- text fields `title`, `seo_title1`, `remark`, `seo_desc`, and `content`
- file field `thumb`
- repeated file field `content_img[]` in placeholder order
- repeated text field `content_img_alt[]` in the same order

Treat only HTTP 200 with JSON `code: 0` as API success. Require `data.article_url` or `data.url`.

## Live-page verification

Before publishing, identify the canonical same-site article listing page from the site's primary
navigation or article archive. Require HTTPS, the same host as the article, HTTP 200, and evidence
that it lists recent articles. Record this URL as `article_listing_url`; do not use a generic
homepage unless it is the site's actual article listing.

For each complete attempt, run the following with the expected number of body images from
`validation.json` (4 or 5), repeating the final argument once for every returned path.
Use the same recorded article URL, listing and palette throughout. Use `--single-attempt`
to avoid nested retries. Save each result separately. HTTP exit 2 means this attempt failed.

```bash
python3 scripts/verify_article.py --single-attempt --url "$ARTICLE_URL" \
  --listing-url "$LISTING_URL" --title-file "$ROW_DIR/title.txt" \
  --theme-colors-file "$ROW_DIR/theme-colors.json" --thumbnail-path "$THUMB_PATH" \
  --expected-content-images "$N" --content-image-path "$BODY_PATH_1" ...
```

After API success, verify the article detail page:

- HTTP 200
- the exact page title appears in rendered page text
- every returned content-image path appears in the detail-page HTML
- every returned content image uses a `.webp` path
- the `responsive-v1` article style marker and `.article-content` wrapper appear in page HTML
- every color variable recorded in the row's `theme-colors.json` appears with the same value in the
  published article CSS
- exactly one `article.article-content` identifies the article body. Reject every descendant
  `nav.article-toc`, including when a template TOC is also present. Ignore template TOCs outside
  the article, before or after it. Record `article_toc_count` and `ignored_template_toc_count`
  separately. A missing or ambiguous article boundary fails verification.
- no unreplaced `[IMAGE_BASE64]` remains

Verify the returned thumbnail separately:

- resolve the returned thumbnail path against the article host
- require the thumbnail asset to return HTTP 200 with non-empty content
- require the thumbnail path to use `.webp`
- require `article_listing_url` to return HTTP 200 and contain the returned thumbnail path

Do not require the thumbnail path to appear on the article detail page. Treat the detail-page,
thumbnail-asset, and listing-page checks as one complete verification attempt. Check immediately.
If any part fails, wait 30 seconds and repeat the complete verification once. Do not submit the
article again while waiting or after the second failure.

A CSS-variable match is not a rendered-theme pass. Also capture the article's computed colors at
mobile and desktop widths and run `scripts/verify_theme_rendering.py` using
[site-theme.md](site-theme.md). Require exact role-to-palette matches before writing `已发布`.
Pass the final `--content-file` so required sample coverage comes from the actual article HTML,
and pass `--article-url` from the publish result/reconciled manifest. Sample every canonical
selector and zero-based element index in both viewports; an incomplete sample set, duplicate
element or another same-site page cannot satisfy this check.
If host CSS overrides an article role, repeat the complete public check once after 30 seconds,
including fresh browser samples. If it still fails, mark `待人工检查`; never repost to fix a color.
Record theme evidence, palette, screenshots and rendered verification paths in the manifest.

## Sheet result states

Only finalize an owned claim. Pass the evidence-backed object below to
`await queue.finish(job, run, result)`. Confirm the returned readback. Time is Asia/Shanghai.
Do not pass an unfiltered error message or a server response as the failure reason.

| Evidence | result | Sheet edit |
| --- | --- | --- |
| Both public checks passed in the same attempt | `{state:"verified",url,http:true,rendered:true}` | F–H 已发布, time, URL |
| Both attempts failed or success receipt lacks complete image paths | `{state:"manual",url}` | F–H 待人工检查, time, URL |
| Unknown POST outcome after reconciliation, no confirmed URL | `{state:"manual"}` | F 待人工检查 only |
| Failure before submission | `{state:"failed",beforePost:true,reason}` | F 失败 with concise reason |
| Publisher returned `{rejected:true}` for HTTP 401/403/405/422 | `{state:"failed",rejected:true,reason}` | F 失败 with concise reason |

Record `state` as `published` or `pending-manual-check` in the manifest after the appropriate
readback. Leave the API success evidence intact if a Sheet operation cannot be verified.
Never automatically clear or retry 处理中, 失败 or 待人工检查.

## Run report

Record non-secret source coordinates, generated artifact paths, researched URLs, validation
metrics, API status, returned article ID/URL, image paths, verification attempts, and final Sheet
state in `manifest.json`. Redact authorization headers and publishing keys.

Include the `product-discovery.json` path, catalogue coverage and any access gaps, and selected
product URLs. When a thumbnail or body image is accepted with minor differences, copy its
`minor_difference_review.disclosure` and `acceptance_reason` into the per-site manifest and user
result, and link the source and final image evidence. Say which details differ; do not describe
this outcome as exact preservation. Identify any incidental text changes and why the text is not
product-identifying or evidence for an article claim. The normal publication/verification status
still applies.
