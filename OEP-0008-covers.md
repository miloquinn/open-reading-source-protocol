# OEP-0008: Anonymous book covers

Status: **Candidate**

Target: **ORSP 1.6 candidate**

## Problem

ORSP has an optional `coverUrl` string. That is enough to name an image, but it
does not describe the image type or dimensions, and it does not say whether the
URL is usable without reader credentials. Sources have therefore returned login
pages, HTML placeholders, anti-hotlink URLs that require an inferred Referer,
and cookies or tokens copied from a user session. Readers cannot distinguish a
broken cover from a valid one without a network attempt, and inconsistent
fallback behavior causes avoidable detail requests and blank results.

Adding cover fields to a new endpoint would be unnecessary. The shared book
object already appears in search, detail, discovery, browse, and ranking
responses, so cover delivery can remain a book-level optional member.

## Proposal

Add an optional `cover` object to the shared book model. Keep `coverUrl`
unchanged.

| Member | Required | Meaning |
| --- | --- | --- |
| `cover.url` | yes | Absolute HTTP(S) image URL, anonymously fetchable |
| `cover.type` | no | Image media type, for example `image/jpeg` or `image/webp` |
| `cover.width` | no | Positive integer width in pixels |
| `cover.height` | no | Positive integer height in pixels |

Example:

```json
{
  "id": "book-1001",
  "title": "Example Book",
  "cover": {
    "url": "https://books.example.org/covers/1001.jpg",
    "type": "image/jpeg",
    "width": 600,
    "height": 900
  },
  "coverUrl": "https://books.example.org/covers/1001.jpg"
}
```

`cover.url` MUST be directly fetchable with an anonymous GET, without Cookie or
Authorization. The response MUST be 2xx with an image `Content-Type`; it MUST
NOT be a login page, HTML placeholder, or an anti-hotlink URL requiring client
inference or extra headers. A source that needs anti-hotlink or token
protection MUST proxy or cache the image itself and publish a stable anonymous
URL.

`cover.type`, when present, MUST be an image media type and MUST agree with the
media type portion of the response `Content-Type` (ignoring optional
parameters). `cover.width` and `cover.height`, when present,
MUST be positive integers. Sources SHOULD provide both dimensions.

Cover fetches follow the existing ORSP redirect rules: at most five redirects,
HTTP(S) targets only, no silent HTTPS-to-HTTP downgrade, and no credential or
private-header forwarding to another origin.

## Client behavior

Readers MUST use this fallback order: `cover`, then `coverUrl`, then the cover
from a fresh book-detail response, then a generated or placeholder image. They
MAY refresh detail only when the originating response has no usable `cover` or
`coverUrl`, or an actual image load or decode fails. A missing or empty
`width`/`height` MUST NOT by itself cause a detail request.

The originating search, list, discovery, browse, or ranking response SHOULD be
the first cover source. Readers MUST bound retries, redirects, downloaded
bytes, decoded pixels, concurrency, and memory or disk caches. Cached responses
MUST remain associated with their source and book; a late response for one book
MUST NOT overwrite another book's image.

A cover load or decode failure MUST NOT invalidate the book metadata or remove
the book from the result. Cover metadata remains display metadata, not proof of
identity, authorization, or content quality.

## Compatibility

- `cover` is optional; `coverUrl` remains valid for existing sources and
  readers.
- No capability, endpoint, path, pagination rule, or identity changes.
- Readers that do not know `cover` ignore it under the existing unknown-member
  rule and continue using `coverUrl`.
- Sources that only expose `coverUrl` remain conformant.
- The change stays within the ORSP 1.6 candidate. It does not define a 1.7
  version.

## Security and privacy

Cover URLs and responses are untrusted. Readers apply the same SSRF,
private-network, DNS-rebinding, redirect, decompression, size, pixel, and
decode limits used for other remote assets. A cover request MUST NOT inherit a
reader's cookies, Authorization header, or other session credentials. A source
MUST NOT publish a URL that only works by copying a user's anti-hotlink state.

Cover image failure is a display fallback, not an error response. Sources and
clients MUST NOT leak authentication material in cover URLs, logs, or cache
keys.

## Conformance evidence

The Dart reference source exposes deterministic 16×16 PNG covers from its
search, detail, discovery, browse, and ranking book objects. The core and
Discovery conformance suites validate the optional cover members on those
surfaces using anonymous requests, bounded bytes, bounded redirects, image
content types, matching declared types, positive dimensions, and HTML/login
placeholder rejection. They validate both `cover` and compatible `coverUrl`
fields independently when both are present and reject explicit null members.
Local guard fixtures also verify that stalled bodies, oversized success or
redirect bodies, and redirect loops fail closed within their limits.

The OpenAPI 3.1 contract defines the `Cover` schema and the optional `Book.cover`
property. `scripts/build_media_openapi.py` preserves both when regenerating the
combined contract. Independent reader and source implementations should record
their cover behavior and failure fallbacks before this candidate can be
considered for a stable release.
