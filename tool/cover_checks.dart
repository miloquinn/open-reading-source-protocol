import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

const maxCoverBytes = 8 * 1024 * 1024;
const maxCoverRedirects = 5;
const maxCoverErrorBytes = 64 * 1024;
const coverRequestTimeout = Duration(seconds: 10);
const coverReadTimeout = Duration(seconds: 10);

class CoverFetch {
  final int status;
  final String? contentType;
  final Uint8List bytes;
  final int redirects;

  const CoverFetch({
    required this.status,
    required this.contentType,
    required this.bytes,
    required this.redirects,
  });
}

/// Checks optional cover members on book objects from one response surface.
///
/// A book without cover or coverUrl is valid. When a source exposes either
/// member, the URL is fetched anonymously with bounded bytes and redirects.
Future<void> checkBookCovers(
  HttpClient client,
  Iterable<Object?> books,
  String surface,
  void Function(bool, String) check, {
  Map<String, CoverFetch>? cache,
}) async {
  for (final rawBook in books) {
    if (rawBook is! Map) continue;
    Map? cover;
    String? coverUrl;
    String? legacyUrl;

    if (rawBook.containsKey('cover')) {
      final rawCover = rawBook['cover'];
      check(rawCover is Map, '$surface cover is an object');
      if (rawCover is Map) {
        cover = rawCover;
        final rawUrl = cover['url'];
        check(
          rawUrl is String && _absoluteHttpUrl(rawUrl),
          '$surface cover URL is absolute HTTP(S)',
        );
        if (rawUrl is String && _absoluteHttpUrl(rawUrl)) {
          coverUrl = rawUrl;
        }
        if (cover.containsKey('type')) {
          final type = cover['type'];
          check(
            type is String && _imageMediaType.hasMatch(type),
            '$surface cover type is an image media type',
          );
        }
        for (final dimension in const ['width', 'height']) {
          if (cover.containsKey(dimension)) {
            final value = cover[dimension];
            check(
              value is int && value > 0,
              '$surface cover $dimension is a positive integer',
            );
          }
        }
      }
    }

    if (rawBook.containsKey('coverUrl')) {
      final rawUrl = rawBook['coverUrl'];
      check(
        rawUrl is String && _absoluteHttpUrl(rawUrl),
        '$surface coverUrl is absolute HTTP(S)',
      );
      if (rawUrl is String && _absoluteHttpUrl(rawUrl)) {
        legacyUrl = rawUrl;
      }
    }
    if (coverUrl == null && legacyUrl == null) continue;

    Future<CoverFetch?> fetch(String label, String url) async {
      try {
        final cached = cache?[url];
        if (cached != null) return cached;
        final fetched = await fetchCover(client, Uri.parse(url));
        cache?[url] = fetched;
        return fetched;
      } catch (error) {
        check(false, '$surface $label fetch failed: $error');
        return null;
      }
    }

    Future<void> validate(String label, String url) async {
      final fetched = await fetch(label, url);
      if (fetched == null) return;
      check(
        fetched.redirects <= maxCoverRedirects,
        '$surface $label respects the redirect limit',
      );
      check(
        fetched.bytes.length <= maxCoverBytes,
        '$surface $label respects the byte limit',
      );
      check(
        fetched.status >= 200 && fetched.status < 300,
        '$surface $label returns 2xx',
      );
      check(
        fetched.contentType != null &&
            fetched.contentType!.toLowerCase().startsWith('image/'),
        '$surface $label uses an image content type',
      );
      check(fetched.bytes.isNotEmpty, '$surface $label has image bytes');
      check(
        !_looksLikeHtml(fetched.bytes),
        '$surface $label is not an HTML or login placeholder',
      );
      if (label == 'cover' && cover?['type'] is String) {
        final declared = _normalizeMediaType(cover!['type'] as String);
        final actual = _normalizeMediaType(fetched.contentType ?? '');
        check(
          declared == actual,
          '$surface cover type agrees with the response',
        );
      }
    }

    if (coverUrl != null) await validate('cover', coverUrl);
    if (legacyUrl != null) await validate('coverUrl', legacyUrl);
  }
}

Future<CoverFetch> fetchCover(
  HttpClient client,
  Uri initialUri, {
  int maxBytes = maxCoverBytes,
  int maxRedirects = maxCoverRedirects,
  int errorBytes = maxCoverErrorBytes,
  Duration requestTimeout = coverRequestTimeout,
  Duration readTimeout = coverReadTimeout,
}) async {
  var current = initialUri;
  var redirects = 0;
  while (true) {
    if (current.scheme != 'http' && current.scheme != 'https') {
      throw StateError('cover URL uses an unsupported scheme');
    }
    final request = await client.getUrl(current).timeout(requestTimeout);
    request
      ..followRedirects = false
      ..headers.removeAll(HttpHeaders.authorizationHeader)
      ..headers.removeAll(HttpHeaders.cookieHeader);
    request.headers.set(HttpHeaders.acceptHeader, 'image/*');
    late HttpClientResponse response;
    try {
      response = await request.close().timeout(requestTimeout);
    } on TimeoutException {
      request.abort();
      rethrow;
    }
    final status = response.statusCode;
    final location = response.headers.value(HttpHeaders.locationHeader);
    if (status >= 300 && status < 400) {
      await _readBounded(response, limit: errorBytes, timeout: readTimeout);
      if (location == null) {
        throw StateError('cover redirect has no Location');
      }
      if (redirects >= maxRedirects) {
        throw StateError('cover exceeds $maxRedirects redirects');
      }
      final next = current.resolve(location);
      if (next.scheme != 'http' && next.scheme != 'https') {
        throw StateError('cover redirect uses an unsupported scheme');
      }
      if (current.scheme == 'https' && next.scheme == 'http') {
        throw StateError('cover redirect downgrades HTTPS to HTTP');
      }
      redirects++;
      current = next;
      continue;
    }

    final contentType =
        response.headers.contentType?.mimeType ??
        response.headers.value(HttpHeaders.contentTypeHeader);
    if (status < 200 || status >= 300) {
      await _readBounded(response, limit: errorBytes, timeout: readTimeout);
      throw StateError('cover returned HTTP $status');
    }
    if (contentType == null ||
        !contentType.toLowerCase().startsWith('image/')) {
      await _readBounded(response, limit: errorBytes, timeout: readTimeout);
      throw StateError('cover did not return an image content type');
    }
    final bytes = await _readBounded(
      response,
      limit: maxBytes,
      timeout: readTimeout,
    );
    return CoverFetch(
      status: status,
      contentType: contentType,
      bytes: bytes,
      redirects: redirects,
    );
  }
}

Future<Uint8List> _readBounded(
  HttpClientResponse response, {
  int limit = maxCoverBytes,
  Duration timeout = coverReadTimeout,
}) {
  final builder = BytesBuilder(copy: false);
  final completer = Completer<Uint8List>();
  StreamSubscription<List<int>>? subscription;
  Timer? timer;

  void fail(Object error) {
    if (completer.isCompleted) return;
    timer?.cancel();
    subscription?.cancel();
    completer.completeError(error);
  }

  timer = Timer(timeout, () {
    fail(StateError('cover read timed out'));
  });
  subscription = response.listen(
    (chunk) {
      if (completer.isCompleted) return;
      if (builder.length + chunk.length > limit) {
        fail(StateError('cover exceeds $limit bytes'));
        return;
      }
      builder.add(chunk);
    },
    onError: fail,
    onDone: () {
      if (completer.isCompleted) return;
      timer?.cancel();
      completer.complete(builder.takeBytes());
    },
    cancelOnError: true,
  );
  return completer.future;
}

bool _absoluteHttpUrl(Object value) {
  if (value is! String) return false;
  final uri = Uri.tryParse(value);
  return uri != null &&
      (uri.scheme == 'http' || uri.scheme == 'https') &&
      uri.host.isNotEmpty;
}

bool _looksLikeHtml(List<int> bytes) {
  final sample = String.fromCharCodes(bytes.take(256)).toLowerCase().trimLeft();
  return sample.startsWith('<!doctype html') ||
      sample.startsWith('<html') ||
      sample.contains('<html');
}

String _normalizeMediaType(String value) =>
    value.split(';').first.trim().toLowerCase();

final _imageMediaType = RegExp(r'^image/[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*$');
