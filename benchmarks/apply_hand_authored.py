"""Install 90 hand-authored natural-language gold queries (30 per fixture).

Keeps the original 10 human-labeled seed queries per fixture and replaces every
 mechanically generated `*-gen-*` query with the curated entries below.
"""

from __future__ import annotations

import json
from pathlib import Path

from repoevidence.bench.fixtures import ensure_fixture, load_manifests
from repoevidence.bench.gold import load_gold, validate_gold

BENCHMARKS = Path(__file__).resolve().parent
CACHE = Path.home() / ".cache" / "repoevidence" / "fixtures"

# (query, type, [(path, start_line, end_line), ...], [required_symbols], notes)
HAND_AUTHORED: dict[str, list[tuple[str, str, list[tuple[str, int, int]], list[str], str]]] = {
    "small-py": [
        ("which helper turns a string or bytes value into raw bytes before signing", "exact_symbol", [("src/itsdangerous/encoding.py", 11, 17)], ["want_bytes"], ""),
        ("how is a signed payload turned into URL-safe base64 text", "exact_symbol", [("src/itsdangerous/encoding.py", 20, 25)], ["base64_encode"], ""),
        ("where is URL-safe base64 text decoded back into bytes", "exact_symbol", [("src/itsdangerous/encoding.py", 28, 38)], ["base64_decode"], ""),
        ("how does the encoder represent an integer as bytes", "exact_symbol", [("src/itsdangerous/encoding.py", 49, 50)], ["int_to_bytes"], ""),
        ("where are bytes converted back into an integer for timestamps", "exact_symbol", [("src/itsdangerous/encoding.py", 53, 54)], ["bytes_to_int"], ""),
        ("which exception is raised when a signature fails verification", "exact_symbol", [("src/itsdangerous/exc.py", 22, 33)], ["BadSignature"], ""),
        ("what error class represents a rejected old timestamp", "exact_symbol", [("src/itsdangerous/exc.py", 60, 63)], ["SignatureExpired"], ""),
        ("which error reports a malformed JSON payload", "exact_symbol", [("src/itsdangerous/exc.py", 92, 106)], ["BadPayload"], ""),
        ("what happens when the fast compiled JSON helper is unavailable", "conceptual", [("src/itsdangerous/_json.py", 7, 18)], ["_CompactJSON"], ""),
        ("how are JSON objects serialized into compact bytes", "exact_symbol", [("src/itsdangerous/_json.py", 15, 18)], ["dumps"], ""),
        ("why does the HMAC algorithm postpone importing hashlib", "conceptual", [("src/itsdangerous/signer.py", 40, 45)], ["_lazy_sha1"], ""),
        ("which algorithm class chooses the digest used for HMAC signatures", "exact_symbol", [("src/itsdangerous/signer.py", 48, 64)], ["HMACAlgorithm"], ""),
        ("how does the signer derive distinct keys from a secret for different salts", "conceptual", [("src/itsdangerous/signer.py", 67, 73)], ["_make_keys_list"], ""),
        ("where is key derivation from secret_key and salt performed", "exact_symbol", [("src/itsdangerous/signer.py", 182, 213)], ["derive_key"], ""),
        ("what method computes the signature string for a payload", "exact_symbol", [("src/itsdangerous/signer.py", 215, 220)], ["get_signature"], ""),
        ("how does the signer attach a signature to the value", "exact_symbol", [("src/itsdangerous/signer.py", 222, 225)], ["sign"], ""),
        ("what happens when an unsigned value fails verification", "exact_symbol", [("src/itsdangerous/signer.py", 244, 256)], ["unsign"], ""),
        ("which method checks signature validity without raising an exception", "exact_symbol", [("src/itsdangerous/signer.py", 258, 266)], ["validate"], ""),
        ("where does the timestamp signer embed the current time into the signed value", "cross_file", [("src/itsdangerous/timed.py", 45, 51), ("src/itsdangerous/signer.py", 222, 225)], ["sign"], ""),
        ("how does the timestamp signer reject a signature older than max_age", "cross_file", [("src/itsdangerous/timed.py", 72, 158), ("src/itsdangerous/exc.py", 60, 63)], ["unsign", "SignatureExpired"], ""),
        ("which method returns the unix timestamp stored in a signed value", "exact_symbol", [("src/itsdangerous/timed.py", 29, 33)], ["get_timestamp"], ""),
        ("how is a unix timestamp turned into a datetime object", "exact_symbol", [("src/itsdangerous/timed.py", 35, 43)], ["timestamp_to_datetime"], ""),
        ("which method validates a timestamped value with a maximum age", "exact_symbol", [("src/itsdangerous/timed.py", 160, 167)], ["validate"], ""),
        ("where does the serializer pick the signer for a given salt", "cross_file", [("src/itsdangerous/serializer.py", 278, 285), ("src/itsdangerous/signer.py", 129, 173)], ["make_signer"], ""),
        ("why does unsigning try multiple salts one after another", "conceptual", [("src/itsdangerous/serializer.py", 287, 307)], ["iter_unsigners"], ""),
        ("how does the serializer encode the payload before signing", "cross_file", [("src/itsdangerous/serializer.py", 271, 276), ("src/itsdangerous/_json.py", 15, 18)], ["dump_payload"], ""),
        ("where is a signed payload decoded back into Python data", "exact_symbol", [("src/itsdangerous/serializer.py", 243, 269)], ["load_payload"], ""),
        ("what happens when loads_unsafe encounters a bad signature", "conceptual", [("src/itsdangerous/serializer.py", 349, 365)], ["loads_unsafe"], ""),
        ("which function decides whether a serializer uses text or bytes", "exact_symbol", [("src/itsdangerous/serializer.py", 33, 37)], ["is_text_serializer"], ""),
        ("is there an MD5 fallback in the HMAC digest selection", "adversarial", [("src/itsdangerous/signer.py", 48, 64)], ["HMACAlgorithm"], "No MD5 fallback exists; HMACAlgorithm.default_digest_method = _lazy_sha1."),
    ],
    "med-ts": [
        ("which function creates a request-scoped error object", "exact_symbol", [("lib/errors.js", 7, 9)], ["createRequestError"], ""),
        ("where is a stack trace attached to a Fastify error", "exact_symbol", [("lib/errors.js", 562, 566)], ["appendStackTrace"], ""),
        ("how does the main request entry point coordinate lifecycle hooks", "conceptual", [("lib/handle-request.js", 25, 104)], ["handleRequest"], ""),
        ("what runs after validation finishes in the request lifecycle", "exact_symbol", [("lib/handle-request.js", 143, 164)], ["validationCompleted"], ""),
        ("which callback handles pre-validation hook execution", "exact_symbol", [("lib/handle-request.js", 123, 141)], ["preValidationCallback"], ""),
        ("how are pre-handler hooks chained before the route handler", "exact_symbol", [("lib/handle-request.js", 166, 186)], ["preHandlerCallback"], ""),
        ("where are all hook categories assembled into a runner", "cross_file", [("lib/hooks.js", 77, 95), ("lib/hooks.js", 97, 185)], ["buildHooks", "hookRunnerApplication"], ""),
        ("how does the onSend hook runner pass control between hooks", "conceptual", [("lib/hooks.js", 282, 351)], ["onSendHookRunner"], ""),
        ("which runner handles hooks that parse a request body", "exact_symbol", [("lib/hooks.js", 355, 398)], ["preParsingHookRunner"], ""),
        ("how does the reply invoke onSend hooks before writing the payload", "cross_file", [("lib/reply.js", 611, 623), ("lib/reply.js", 645, 774)], ["onSendHook", "onSendEnd"], ""),
        ("where does the reply wrap serialization errors", "exact_symbol", [("lib/reply.js", 607, 609)], ["wrapSerializationError"], ""),
        ("how is the HTTP payload written for a standard response", "exact_symbol", [("lib/reply.js", 780, 798)], ["writePayload"], ""),
        ("what happens when the response stream emits an error", "exact_symbol", [("lib/reply.js", 827, 829)], ["logStreamError"], ""),
        ("which function sends a web stream response", "exact_symbol", [("lib/reply.js", 849, 927)], ["sendWebStream"], ""),
        ("which function compiles schemas for response serialization", "cross_file", [("lib/validation.js", 20, 63), ("lib/reply.js", 1172, 1178)], ["compileSchemasForSerialization", "serialize"], ""),
        ("which function compiles schemas for request validation", "exact_symbol", [("lib/validation.js", 281, 368)], ["compileSchemasForValidation"], ""),
        ("why does schema compilation lowercase header names", "exact_symbol", [("lib/validation.js", 86, 219)], ["lowerCaseHeadersSchema"], ""),
        ("where are external header references located in a schema", "impact", [("lib/validation.js", 231, 250), ("lib/validation.js", 86, 219)], ["findExternalHeaderRef", "lowerCaseHeadersSchema"], ""),
        ("how are validation failures wrapped into user-facing errors", "exact_symbol", [("lib/validation.js", 526, 540)], ["wrapValidationError"], ""),
        ("where is the content-type parser registry created", "exact_symbol", [("lib/content-type-parser.js", 33, 42)], ["ContentTypeParser"], ""),
        ("how does the parser accumulate raw request body chunks", "exact_symbol", [("lib/content-type-parser.js", 271, 382)], ["rawBody"], ""),
        ("which function registers a custom content-type parser", "exact_symbol", [("lib/content-type-parser.js", 422, 442)], ["addContentTypeParser"], ""),
        ("how is the JSON request body parser built by default", "exact_symbol", [("lib/content-type-parser.js", 384, 400)], ["getDefaultJsonParser"], ""),
        ("which function constructs the routing table and normalizes HTTP methods", "conceptual", [("lib/route.js", 80, 652)], ["buildRouting"], ""),
        ("where are custom routing constraint strategies registered", "exact_symbol", [("lib/route.js", 137, 140)], ["addConstraintStrategy"], ""),
        ("which method prepares a route before registration", "exact_symbol", [("lib/route.js", 151, 179)], ["prepareRoute"], ""),
        ("how does the fastify instance register lifecycle hooks", "cross_file", [("fastify.js", 625, 680), ("lib/hooks.js", 97, 185)], ["addHook", "hookRunnerApplication"], ""),
        ("where does fastify install its default not-found route", "exact_symbol", [("fastify.js", 692, 702)], ["defaultRoute"], ""),
        ("which TypeScript interface describes options for a route shorthand", "exact_symbol", [("types/route.d.ts", 52, 127)], ["RouteShorthandOptions"], ""),
        ("is there a deprecated callback-style route handler in the fastify core", "adversarial", [("lib/handle-request.js", 106, 121)], ["handler"], "No legacy callback-style routing; this is the promise-based handler."),
    ],
    "large-go": [
        ("where is the root cobra command assembled for the gh CLI", "conceptual", [("pkg/cmd/root/root.go", 65, 265)], ["NewCmdRoot"], ""),
        ("which type represents an authentication error at the CLI root", "exact_symbol", [("pkg/cmd/root/root.go", 57, 59)], ["AuthError"], ""),
        ("how does the help topic command render a named help page", "exact_symbol", [("pkg/cmd/root/help_topic.go", 335, 357)], ["NewCmdHelpTopic"], ""),
        ("which function provides the help text for a help topic", "exact_symbol", [("pkg/cmd/root/help_topic.go", 359, 365)], ["helpTopicHelpFunc"], ""),
        ("how are aliases expanded into shell commands", "exact_symbol", [("pkg/cmd/root/alias.go", 81, 104)], ["expandAlias"], ""),
        ("which function locates the user's shell when expanding shell aliases", "exact_symbol", [("pkg/cmd/root/alias.go", 127, 139)], ["findSh"], ""),
        ("where is the main help writer that formats command groups", "conceptual", [("pkg/cmd/root/help.go", 125, 223)], ["WriteHelp"], ""),
        ("which helper removes shared indentation from help text", "exact_symbol", [("pkg/cmd/root/help.go", 304, 328)], ["dedent"], ""),
        ("how does the CLI build the list of aliases for documentation", "exact_symbol", [("pkg/cmd/root/help.go", 330, 349)], ["BuildAliasList"], ""),
        ("which function formats a command reference for the docs", "exact_symbol", [("pkg/cmd/root/help_reference.go", 43, 52)], ["stringifyReference"], ""),
        ("how does the extension command check for updates in the background", "exact_symbol", [("pkg/cmd/root/extension.go", 93, 99)], ["checkForExtensionUpdate"], ""),
        ("which error type carries the exit code of an external extension", "exact_symbol", [("pkg/cmd/root/extension.go", 18, 20)], ["ExternalCommandExitError"], ""),
        ("how is a new configuration object initialized", "exact_symbol", [("internal/config/config.go", 51, 59)], ["NewConfig"], ""),
        ("where is a single configuration entry read with a default fallback", "exact_symbol", [("internal/config/config.go", 83, 95)], ["GetOrDefault"], ""),
        ("which method writes a configuration value back to disk", "exact_symbol", [("internal/config/config.go", 107, 118)], ["Set"], ""),
        ("where is the configuration file persisted", "exact_symbol", [("internal/config/config.go", 120, 122)], ["Write"], ""),
        ("which method migrates old configuration keys", "conceptual", [("internal/config/config.go", 212, 239)], ["Migrate"], ""),
        ("how is the cache directory resolved from the configuration", "exact_symbol", [("internal/config/config.go", 241, 243)], ["CacheDir"], ""),
        ("which helper supplies the default value for a config entry", "exact_symbol", [("internal/config/config.go", 245, 252)], ["defaultFor"], ""),
        ("where does the config decide which authentication token is active", "exact_symbol", [("internal/config/config.go", 355, 387)], ["ActiveToken"], ""),
        ("which method refreshes an expiring credential before returning it", "exact_symbol", [("internal/config/config.go", 392, 404)], ["ActiveTokenWithRefresh"], ""),
        ("how does the CLI log out the current user cleanly", "exact_symbol", [("internal/config/config.go", 640, 646)], ["Logout"], ""),
        ("where does login complete after credentials are gathered", "exact_symbol", [("internal/config/config.go", 587, 604)], ["completeLogin"], ""),
        ("which method switches the active user for a host", "exact_symbol", [("internal/config/config.go", 606, 636)], ["SwitchUser"], ""),
        ("how does the config map an API host back to a web host", "exact_symbol", [("internal/config/config.go", 498, 514)], ["HostForAPIHost"], ""),
        ("which method resolves the default host for API calls", "exact_symbol", [("internal/config/config.go", 524, 529)], ["DefaultHost"], ""),
        ("what happens when a keyring token is requested for a specific user", "cross_file", [("internal/config/config.go", 452, 458), ("internal/config/config.go", 442, 444)], ["TokenFromKeyringForUser", "TokenFromKeyring"], ""),
        ("which methods rely on the configuration cache directory", "impact", [("internal/config/config.go", 241, 243), ("internal/config/config.go", 51, 59)], ["CacheDir", "NewConfig"], ""),
        ("what config entries are read when setting up the root command", "cross_file", [("pkg/cmd/root/root.go", 65, 265), ("internal/config/config.go", 131, 136)], ["NewCmdRoot", "Authentication"], ""),
        ("does the root command implement a legacy interactive shell mode", "adversarial", [("pkg/cmd/root/alias.go", 20, 51)], ["NewCmdShellAlias"], "Only shell alias expansion exists; there is no interactive shell mode."),
    ],
}


def main() -> None:
    for manifest in load_manifests(BENCHMARKS):
        root = ensure_fixture(manifest, CACHE)
        gold_path = BENCHMARKS / "gold" / manifest.gold_file
        seeds = [q for q in load_gold(gold_path) if "-gen-" not in q.id]
        authored = HAND_AUTHORED[manifest.id]
        lines = [json.dumps(q.to_dict(), ensure_ascii=False) for q in seeds]
        for idx, (text, qtype, spans, syms, notes) in enumerate(authored, start=1):
            qid = f"{manifest.id[:2]}-hand-{idx:02d}"
            lines.append(
                json.dumps(
                    {
                        "id": qid,
                        "fixture": manifest.id,
                        "query": text,
                        "type": qtype,
                        "required_spans": [
                            {"path": p, "start_line": lo, "end_line": hi} for p, lo, hi in spans
                        ],
                        "required_symbols": syms,
                        "distractor_paths": [],
                        "notes": notes,
                    },
                    ensure_ascii=False,
                )
            )
        gold_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        errors = validate_gold(load_gold(gold_path), root, manifest.id)
        if errors:
            raise SystemExit(f"Gold validation failed for {manifest.id}: {errors[:8]}")
        print(f"{manifest.id}: {len(seeds)} seeds + {len(authored)} hand-authored = {len(lines)}")


if __name__ == "__main__":
    main()
