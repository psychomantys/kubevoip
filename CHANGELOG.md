# Changelog

All notable changes to KubeVoIP are documented in this file.

## Unreleased

### Added

- AsteriskPool `spec.extraVolumes` and `spec.extraVolumeMounts` accept
  Kubernetes core/v1-shaped Volume / VolumeMount objects and append them to the
  Asterisk StatefulSet after the operator-managed `config` Secret. The volume
  name `config` remains reserved.
- `SIPGateway.spec.fix.aggressiveSbcPrivateContact.enabled` (default `true`)
  to recover ACK/BYE when aggressive SBCs replace a private Asterisk `Contact`
  with the public edge address, including Contact rewrite on AsteriskPool `2xx`
  replies (using the first `SIPGateway.spec.ports` entry). Destination recovery
  is trunk-gated, stored in PostgreSQL (`kubevoip_asterisk_callee`) with a
  per-pod `htable` L1 cache for multi-replica safety. Set `enabled: false` to
  keep the previous Kamailio script.
- `SIPGateway.spec.fix.inDialogValidation.enabled` (default `true`) to accept
  in-dialog requests only against dialog state (`is_known_dlg()` or shared
  `kubevoip_dialog` tag match), gate `CANCEL` on `t_check_trans()`, move
  `rtpengine_delete()` after validation, block public non-trunk callers from
  private/cluster destinations unless listed in `NetworkProfile.localNetworks`,
  and purge expired `kubevoip_dialog` / `kubevoip_asterisk_callee` rows on a
  timer. Set `enabled: false` to restore the previous unvalidated script.
- Operator IPv4 `A`-record resolution for hostname external addresses: status
  `advertisedIps` (and gateway `internalAdvertisedIps`), Kamailio
  `alias=<ip>:<port>` entries for each configured SIP port while keeping
  hostname advertise/Record-Route/Contact, RTPengine equal round-robin
  advertise interfaces (`external:N`), roll on IP-set change, and last-known
  IP cache when DNS fails after a prior success.

### Changed

- `SIPGateway.spec.ports` accepts integers or strings with an optional
  `:UDP` / `:TCP` / `:ALL` suffix. Bare ports and `:ALL` still expand with
  `spec.transports`; `:TCP` / `:UDP` override transports for that port. The
  gateway Service and Kamailio Deployment now expose matching listen bindings
  (including `containerPorts`).

## [0.6.9] - 2026-11-05

### Added

- `SIPGateway.spec.transports` selects the SIP transports Kamailio listens on
  and the gateway Service exposes. It defaults to `udp` and `tcp`; set it to
  `["udp"]` to keep the previous UDP-only behavior.
- `SIPGateway.spec.ports` selects the SIP listen ports Kamailio binds and the
  gateway Service exposes for each configured transport. It defaults to
  `[5060]`.
- `AsteriskPool.spec.env` and `AsteriskPool.spec.envFrom` for Kubernetes-style
  container environment variables and config/secret references.
- `AsteriskPool.spec.extensions`, `pjsip`, and `rtp` overlays to append or
  override rendered Asterisk configuration fragments.
- Build workflow that publishes multi-architecture operator images on release
  tags.

### Fixed

- SIP-user calls to `AsteriskPool` no longer rewrite the `200 OK` Contact to the
  gateway address. Trunk calls keep the rewrite. Non-trunk in-dialog requests
  whose Request-URI is the gateway itself recover the stored Asterisk
  destination, which stops the ACK from hairpinning through the load balancer
  and NAT gateway and hanging up at SIP Timer H (~32s).
- AsteriskPool / voicemail `2xx` replies re-bind `kubevoip_asterisk_callee` and
  `kubevoip_dialog.downstream_uri` from the answering pod (`Contact` private IP,
  else `$si`, else cluster Contact host) before trunk Contact rewrite, so
  multi-replica Asterisk ACK/BYE GUARD paths target the pod that answered
  instead of Service DNS. Contact host/port parsing uses Kamailio 5.6
  `$(ct{nameaddr.uri}{uri.host})` transforms; `$ct.fields.*` is not available
  and previously made the gateway ConfigMap fail to load.

## [0.6.8] - 2026-06-26

### Changed

- Moved platform Helm chart source and chart publishing ownership to
  `kubevoip/charts`; this repository now publishes only the operator image and
  dispatches the reviewed chart release flow.
- Added Artifact Hub discovery metadata and a PNG logo asset for chart listing
  compatibility.
- Added release dispatch support for the CLI API sync workflow.

## [0.6.7] - 2026-06-26

### Added

- Release workflow dispatch for the new `kubevoip/charts` Helm chart
  repository, while keeping the platform chart publish path as the migration
  fallback until the chart repository has proven a full release.

## [0.6.6] - 2026-06-26

### Added

- Opt-in active/passive Kopf operator failover HA with namespaced
  `KopfPeering`, configurable operator replicas, preferred pod anti-affinity,
  and guarded Helm rendering to prevent unsafe multi-replica standalone
  operators.

## [0.6.5] - 2026-06-26

### Fixed

- Escaped SIP header and SDP line breaks at runtime so
  `kubevoip_sip_message` is emitted as one physical stdout log line.

## [0.6.4] - 2026-06-26

### Changed

- SIP header and SDP body logging now emits one single-line
  `kubevoip_sip_message` event per SIP message, with escaped headers and SDP in
  the same log row for better Loki searchability.

## [0.6.3] - 2026-06-26

### Fixed

- Made the release workflow tolerate an existing GitHub release and made
  integration waits account for operator-created workloads before checking
  their readiness.

## [0.6.2] - 2026-06-26

### Added

- Optional `SIPGateway.spec.observability.sipHeaders.enabled` setting to log
  SIP request and reply headers from Kamailio to stdout with the
  `kubevoip_sip_headers` marker.
- Optional `SIPGateway.spec.observability.sdp.enabled` setting to log SDP
  request and reply bodies from Kamailio to stdout with the
  `kubevoip_sdp_body` marker.

## [0.6.1] - 2026-06-26

### Fixed

- Avoid duplicate HOMER SIP capture records by relying on Kamailio
  transaction/dialog capture mode without also setting trace flags or calling
  immediate `sip_trace()`.

## [0.6.0] - 2026-06-26

### Added

- Optional `SIPGateway.spec.observability.capture` settings for HOMER/HEP
  SIP capture export from Kamailio.
- Safe Kamailio `kubevoip_sip_event` summary logs for SIP request,
  authentication, routing, and RTPengine offer/answer/delete stages.
- RTPengine startup and session activity logging guidance through container
  stdout/stderr.
- Explicit Asterisk console logger configuration.
- Operator and user documentation for vendor-neutral SIP/RTP observability.

### Changed

- Kamailio configuration now loads `siptrace` only when HOMER capture is
  enabled and keeps stdout summary logs enabled either way.
- The platform chart now pins the operator image to `v0.6.0`; split runtime
  images remain on the current `v0.5.0` component releases.

## [0.5.0] - 2026-06-18

### Added

- SQLAlchemy ORM models and Alembic migrations for the PostgreSQL runtime
  schema.
- `bump-my-version` release-bump configuration for platform version files.
- Packaged Jinja templates for Kamailio and Asterisk generated configuration.

### Changed

- The platform chart now pins the split Kamailio, RTPengine, and Asterisk
  runtime images to `v0.5.0`.
- The operator now runs Alembic migrations before database reconciliation and
  keeps compatibility with existing pre-Alembic runtime schemas.
- The operator image now installs with `uv` and uses a strict Docker build
  context allowlist.
- README and security documentation now describe only the current install path,
  leaving release history to this changelog.

### Removed

- Raw SQL migration files and old migration guide documents.
- Unused example and integration files that no longer match the current
  quickstart flow.
- The legacy `examples/` directory; the CLI-backed quickstart is now the
  supported way to create a demo platform.

## [0.4.3] - 2026-06-17

### Changed

- Pin the platform chart to `v0.4.3` runtime images from the split Kamailio,
  RTPengine, and Asterisk repositories.
- Runtime packages now publish with repository-specific OCI source labels so
  GHCR links each image to its component repository.

## [0.4.2] - 2026-06-17

### Changed

- Runtime images now build from separate component repositories:
  `kubevoip-kamailio`, `kubevoip-rtpengine`, and `kubevoip-asterisk`.
- The platform repository now publishes only the operator image and Helm chart.
- The Asterisk runtime image was renamed from `kubevoip-asterisk-worker` to
  `kubevoip-asterisk`.

## [0.4.1] - 2026-06-17

### Changed

- Project ownership moved to `kubevoip/kubevoip`.
- Release images and the OCI Helm chart now publish under `ghcr.io/kubevoip`.

## [0.4.0] - 2026-06-17

### Added

- `CallScope` and `DialPolicy` APIs for route visibility and caller
  authorization.
- PostgreSQL-backed runtime tables for SIP users, trunks, routes, scopes, and
  policies.
- Realm-bound HA1 storage for outbound digest trunks so raw provider passwords
  are not stored in PostgreSQL.

### Changed

- `SIPUser` now requires `dialPolicyRef`.
- `CallRoute` now requires `scopeRef`.
- Trusted inbound `SIPTrunk` CIDRs now require `inbound.dialPolicyRef`.
- Kamailio now looks up route and trunk runtime data from PostgreSQL instead
  of rendering it into ConfigMaps. Normal user, trunk, route, scope, and policy
  changes no longer roll Kamailio pods.

## [0.3.0] - 2026-06-17

### Added

- First-class `SIPTrunk` and `CallRoute` APIs for provider-neutral trunking and
  ordered routing.
- Secret-backed per-trunk caller ID and outbound digest authentication support
  for provider challenge responses.
- Manual v0.3 migration documentation for converting embedded gateway trunks
  and routes into standalone resources.

### Changed

- `SIPGateway.spec.trunks` and `SIPGateway.spec.routes` were removed as an
  intentional alpha API break. Gateways now reconcile same-namespace
  `SIPTrunk` and `CallRoute` resources that reference them.
- Primary docs and integration fixtures now use generic provider terminology
  and example domains.

### Removed

- The global Helm outbound caller ID setting is no longer part of the
  documented platform API.

## [0.2.7] - 2026-06-17

### Added

- RTPengine Deployments now use preferred pod anti-affinity so relay replicas
  are spread across Kubernetes nodes when capacity allows.

## [0.2.6] - 2026-06-16

### Fixed

- Release builds now publish the operator image without reusing cached source
  layers and verify the pushed image contains the AsteriskPool service split
  before creating the multi-architecture release tag.

## [0.2.5] - 2026-06-16

### Fixed

- Asterisk pools now expose a normal internal ClusterIP service for Kamailio
  routing while retaining a separate headless service for StatefulSet identity,
  avoiding stale headless-service DNS during worker replacement.

## [0.2.4] - 2026-06-16

### Fixed

- Outbound trunk calls now rewrite the SIP Request-URI host to the configured
  trunk termination domain before relay.
- Outbound trunk calls can optionally present a caller ID from a deployment
  environment variable while the production caller-ID API is designed.

## [0.2.3] - 2026-06-16

### Fixed

- SIP gateways now advertise separate internal and external Record-Route
  addresses for trunk-to-user calls, including Kamailio aliases and `r2=on`
  route-pair markers so internal phones can tear down dialogs reliably.

## [0.2.2] - 2026-06-15

### Fixed

- Namespace-scoped operator installs now include read-only cluster discovery
  permissions for Namespaces and CRDs, avoiding noisy Kopf startup retries
  without granting cross-namespace Secret access.

## [0.2.1] - 2026-06-15

### Fixed

- LoadBalancer-backed SIP gateways and media relays now create their Services
  before waiting for provider-assigned ingress addresses.
- Pending LoadBalancer address discovery now reports a retrying
  `WaitingForLoadBalancer` condition.

### Changed

- Operator installations are namespace-scoped and use a Role and RoleBinding.
  Install one Helm release per managed telephony namespace.

## [0.2.0] - 2026-06-15

### Added

- Experimental `NetworkProfile`, `SIPUser`, `MediaRelay`, `AsteriskPool`, and
  `SIPGateway` APIs.
- Kamailio, userspace RTPengine, PostgreSQL subscriber reconciliation, and
  private Asterisk application workers.
- Explicit, Service-discovered, component-level, and per-relay external
  address handling.
- Versioned Kamailio database migration.
