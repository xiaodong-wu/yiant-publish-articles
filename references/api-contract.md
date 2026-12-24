# WUZHICMS publishing API contract

## Request

Send `multipart/form-data` to:

`https://www.yianttech.com/index.php?m=autocreate&f=index&v=autocreate`

Use `scripts/publish_article.py --site-host www.yianttech.com` to construct this route. The script rejects
wrong hosts, paths, missing/duplicate/extra route parameters, and POST redirects before they can
be used as alternate publishing destinations. See `publishing.md` for the local route check,
live reachability preflight, and localhost-only test exception.

Required header:

`Authorization: Bearer <webkey>`

Required text fields:

- `title`
- `seo_title1`
- `remark`
- `seo_desc`
- `content`

Required files:

- `thumb`: one WebP thumbnail
- `content_img[]`: 4 or 5 WebP body images in this client, according to the validated length

Required repeated fields for the Yiant workflow

- `content_img_alt[]`: one accurate English alt text per body image

Place `[IMAGE_BASE64]` in `content` once per body image. The server replaces each occurrence with
the next uploaded image tag. Placeholder count and body-image count must match.

This skill uses the array form only. A successful credential-free GET preflight (405)
does not prove server acceptance of 5 images. Do not drop an image or resubmit after rejection.

## Success response (illustrative, image list abbreviated)

```json
{
  "code": 0,
  "msg": "Success",
  "data": {
    "id": 123,
    "article_url": "https://www.yianttech.com/blog/article.html",
    "thumb_path": "/uploadfile/2026/07/30/thumb.webp",
    "thumb_url": "https://www.yianttech.com/uploadfile/2026/07/30/thumb.webp",
    "content_images": [
      {
        "path": "/uploadfile/2026/07/30/body-1.webp",
        "url": "https://www.yianttech.com/uploadfile/2026/07/30/body-1.webp"
      }
    ],
    "created_at": "2026-07-30 14:00:00"
  }
}
```

## Errors

- `401`: missing or malformed bearer token
- `403`: invalid publishing key
- `405`: method other than POST
- `422`: missing field, invalid WebP upload, or placeholder/image-count mismatch
- `500`: server-side storage or content insertion failure

Do not retry a POST automatically when the outcome is unknown. Check the site and Sheet first.
