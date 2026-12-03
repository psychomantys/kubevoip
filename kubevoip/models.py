"""Validated custom-resource models."""

import ipaddress
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from kubevoip.config import (
    DEFAULT_ASTERISK_WORKER_IMAGE,
    DEFAULT_KAMAILIO_IMAGE,
    DEFAULT_RTPENGINE_IMAGE,
    MAX_PLATFORM_RTP_PORTS,
)


class Model(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")


def validate_external_address(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        ipaddress.ip_address(value)
        return value
    except ValueError:
        if len(value) > 253 or not re.fullmatch(
            r"(?=.{1,253}\.?$)(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)*[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.?",
            value,
        ):
            raise ValueError("external address must be an IP address or hostname") from None
        return value


class SecretKeyRef(Model):
    name: str = Field(min_length=1)
    key: str = Field(min_length=1)


class LocalReference(Model):
    name: str = Field(min_length=1)


class ServiceSpec(Model):
    type: Literal["ClusterIP", "NodePort", "LoadBalancer"] = "ClusterIP"
    external_traffic_policy: Literal["Cluster", "Local"] = Field(default="Cluster", alias="externalTrafficPolicy")
    annotations: dict[str, str] = Field(default_factory=dict)


class ExternalAddressSpec(Model):
    value: str | None = Field(default=None, min_length=1)
    source: Literal["Service"] | None = None

    _validate_value = field_validator("value")(validate_external_address)

    @model_validator(mode="after")
    def validate_source(self) -> "ExternalAddressSpec":
        if not self.value and not self.source:
            raise ValueError("externalAddress requires value or source")
        return self


class NetworkProfileSpec(Model):
    external_address: ExternalAddressSpec = Field(alias="externalAddress")
    local_networks: list[str] = Field(default_factory=list, alias="localNetworks")

    @model_validator(mode="after")
    def validate_networks(self) -> "NetworkProfileSpec":
        for network in self.local_networks:
            ipaddress.ip_network(network, strict=False)
        return self


class MediaRange(Model):
    start: int = Field(ge=1, le=65535)
    end: int = Field(ge=1, le=65535)

    @model_validator(mode="after")
    def validate_range(self) -> "MediaRange":
        if self.start > self.end:
            raise ValueError("media.start must be less than or equal to media.end")
        if self.end - self.start + 1 > MAX_PLATFORM_RTP_PORTS:
            raise ValueError(f"media range cannot exceed {MAX_PLATFORM_RTP_PORTS} ports")
        return self


class ReplicaOverride(Model):
    replica: int = Field(ge=0)
    external_address: str = Field(alias="externalAddress", min_length=1)

    _validate_address = field_validator("external_address")(validate_external_address)


class MediaRelayNetwork(Model):
    mode: Literal["Service", "HostNetwork"] = "Service"
    external_address: str | None = Field(default=None, alias="externalAddress", min_length=1)
    service: ServiceSpec = Field(default_factory=ServiceSpec)
    replica_overrides: list[ReplicaOverride] = Field(default_factory=list, alias="replicaOverrides")

    _validate_address = field_validator("external_address")(validate_external_address)


class MediaRelaySpec(Model):
    replicas: int = Field(default=1, ge=1, le=32)
    image: str = Field(default=DEFAULT_RTPENGINE_IMAGE, min_length=1)
    network_profile_ref: LocalReference = Field(alias="networkProfileRef")
    media: MediaRange
    network: MediaRelayNetwork = Field(default_factory=MediaRelayNetwork)

    @model_validator(mode="after")
    def validate_replicas(self) -> "MediaRelaySpec":
        ports = self.media.end - self.media.start + 1
        if ports < self.replicas:
            raise ValueError("media range must contain at least one port per replica")
        indexes = [item.replica for item in self.network.replica_overrides]
        if len(indexes) != len(set(indexes)) or any(index_ >= self.replicas for index_ in indexes):
            raise ValueError("replica overrides must be unique and reference an existing replica")
        if self.network.service.type == "NodePort":
            raise ValueError("MediaRelay supports only ClusterIP and LoadBalancer Services")
        return self


class VoicemailApplicationSpec(Model):
    enabled: bool = False
    main_extension: str = Field(default="700", alias="mainExtension", pattern=r"^[0-9]+$")
    main_mailbox: str | None = Field(default=None, alias="mainMailbox", pattern=r"^[0-9]+$")
    deposit_extension: str = Field(default="701", alias="depositExtension", pattern=r"^[0-9]+$")

    @model_validator(mode="after")
    def validate_extensions(self) -> "VoicemailApplicationSpec":
        if self.main_extension == self.deposit_extension:
            raise ValueError("voicemail mainExtension and depositExtension must be different")
        return self


class ApplicationsSpec(Model):
    echo_extension: str = Field(default="600", alias="echoExtension", pattern=r"^[0-9]+$")
    voicemail: VoicemailApplicationSpec = Field(default_factory=VoicemailApplicationSpec)


class DatabaseSecretRef(Model):
    name: str = Field(min_length=1)


class ObjectFieldSelector(Model):
    api_version: str | None = Field(default=None, alias="apiVersion")
    field_path: str = Field(alias="fieldPath", min_length=1)


class ResourceFieldSelector(Model):
    container_name: str | None = Field(default=None, alias="containerName")
    resource: str = Field(min_length=1)
    divisor: str | None = None


class ConfigMapKeySelector(Model):
    name: str | None = None
    key: str = Field(min_length=1)
    optional: bool | None = None


class SecretKeySelector(Model):
    name: str | None = None
    key: str = Field(min_length=1)
    optional: bool | None = None


class EnvVarSource(Model):
    field_ref: ObjectFieldSelector | None = Field(default=None, alias="fieldRef")
    resource_field_ref: ResourceFieldSelector | None = Field(default=None, alias="resourceFieldRef")
    config_map_key_ref: ConfigMapKeySelector | None = Field(default=None, alias="configMapKeyRef")
    secret_key_ref: SecretKeySelector | None = Field(default=None, alias="secretKeyRef")


class EnvVar(Model):
    name: str = Field(min_length=1)
    value: str | None = None
    value_from: EnvVarSource | None = Field(default=None, alias="valueFrom")


class ConfigMapEnvSource(Model):
    name: str | None = None
    optional: bool | None = None


class SecretEnvSource(Model):
    name: str | None = None
    optional: bool | None = None


class EnvFromSource(Model):
    prefix: str | None = None
    config_map_ref: ConfigMapEnvSource | None = Field(default=None, alias="configMapRef")
    secret_ref: SecretEnvSource | None = Field(default=None, alias="secretRef")

    @model_validator(mode="after")
    def validate_source(self) -> "EnvFromSource":
        if not self.config_map_ref and not self.secret_ref:
            raise ValueError("envFrom requires configMapRef or secretRef")
        return self


class KeyToPath(Model):
    key: str = Field(min_length=1)
    path: str = Field(min_length=1)
    mode: int | None = None


class ConfigMapVolumeSource(Model):
    name: str | None = None
    optional: bool | None = None
    default_mode: int | None = Field(default=None, alias="defaultMode")
    items: list[KeyToPath] | None = None


class SecretVolumeSource(Model):
    secret_name: str | None = Field(default=None, alias="secretName")
    optional: bool | None = None
    default_mode: int | None = Field(default=None, alias="defaultMode")
    items: list[KeyToPath] | None = None


class EmptyDirVolumeSource(Model):
    medium: str | None = None
    size_limit: str | None = Field(default=None, alias="sizeLimit")


class PersistentVolumeClaimVolumeSource(Model):
    claim_name: str = Field(alias="claimName", min_length=1)
    read_only: bool | None = Field(default=None, alias="readOnly")


class Volume(Model):
    name: str = Field(min_length=1)
    config_map: ConfigMapVolumeSource | None = Field(default=None, alias="configMap")
    secret: SecretVolumeSource | None = None
    empty_dir: EmptyDirVolumeSource | None = Field(default=None, alias="emptyDir")
    persistent_volume_claim: PersistentVolumeClaimVolumeSource | None = Field(
        default=None, alias="persistentVolumeClaim"
    )

    @model_validator(mode="after")
    def validate_source(self) -> "Volume":
        if not self.config_map and not self.secret and not self.empty_dir and not self.persistent_volume_claim:
            raise ValueError("volume requires configMap, secret, emptyDir, or persistentVolumeClaim")
        return self


class VolumeMount(Model):
    name: str = Field(min_length=1)
    mount_path: str = Field(alias="mountPath", min_length=1)
    read_only: bool | None = Field(default=None, alias="readOnly")
    sub_path: str | None = Field(default=None, alias="subPath")
    sub_path_expr: str | None = Field(default=None, alias="subPathExpr")
    mount_propagation: str | None = Field(default=None, alias="mountPropagation")
    recursive_read_only: str | None = Field(default=None, alias="recursiveReadOnly")


class AsteriskConfigOverlay(Model):
    extra: str | None = None
    override: str | None = None


class AsteriskPoolServiceSpec(Model):
    annotations: dict[str, str] = Field(default_factory=dict)


class AsteriskPoolSpec(Model):
    replicas: int = Field(default=1, ge=1, le=32)
    image: str = Field(default=DEFAULT_ASTERISK_WORKER_IMAGE, min_length=1)
    database_secret_ref: DatabaseSecretRef | None = Field(default=None, alias="databaseSecretRef")
    applications: ApplicationsSpec = Field(default_factory=ApplicationsSpec)
    extensions: AsteriskConfigOverlay = Field(default_factory=AsteriskConfigOverlay)
    pjsip: AsteriskConfigOverlay = Field(default_factory=AsteriskConfigOverlay)
    rtp: AsteriskConfigOverlay = Field(default_factory=AsteriskConfigOverlay)
    env: list[EnvVar] = Field(default_factory=list)
    env_from: list[EnvFromSource] = Field(default_factory=list, alias="envFrom")
    extra_volumes: list[Volume] = Field(default_factory=list, alias="extraVolumes")
    extra_volume_mounts: list[VolumeMount] = Field(default_factory=list, alias="extraVolumeMounts")
    service: AsteriskPoolServiceSpec = Field(default_factory=AsteriskPoolServiceSpec)

    @model_validator(mode="after")
    def validate_voicemail_database(self) -> "AsteriskPoolSpec":
        if self.applications.voicemail.enabled and not self.database_secret_ref:
            raise ValueError("voicemail requires databaseSecretRef")
        return self

    @model_validator(mode="after")
    def validate_extra_volumes(self) -> "AsteriskPoolSpec":
        names = [volume.name for volume in self.extra_volumes]
        if "config" in names:
            raise ValueError('extraVolumes name "config" is reserved')
        if len(names) != len(set(names)):
            raise ValueError("extraVolumes names must be unique")
        known = set(names)
        for mount in self.extra_volume_mounts:
            if mount.name not in known:
                raise ValueError(f'extraVolumeMounts name "{mount.name}" must match an extraVolumes name')
        return self


class SIPUserSpec(Model):
    gateway_ref: LocalReference = Field(alias="gatewayRef")
    dial_policy_ref: LocalReference = Field(alias="dialPolicyRef")
    extension: str = Field(pattern=r"^[0-9]+$", max_length=20)
    auth_username: str = Field(alias="authUsername", pattern=r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$", max_length=40)
    caller_id: str | None = Field(default=None, alias="callerId", max_length=80)
    password_secret_ref: SecretKeyRef = Field(alias="passwordSecretRef")


class HomerCaptureSpec(Model):
    enabled: bool = False
    type: Literal["Homer"] = "Homer"
    hep_address: str = Field(default="homer-heplify.telemetry.svc.cluster.local", alias="hepAddress", min_length=1, max_length=253)
    hep_port: int = Field(default=9060, alias="hepPort", ge=1, le=65535)
    hep_transport: Literal["udp"] = Field(default="udp", alias="hepTransport")
    capture_mode: Literal["transaction", "dialog"] = Field(default="transaction", alias="captureMode")
    include_payload: bool = Field(default=True, alias="includePayload")

    _validate_hep_address = field_validator("hep_address")(validate_external_address)

    @model_validator(mode="after")
    def validate_payload(self) -> "HomerCaptureSpec":
        if self.enabled and not self.include_payload:
            raise ValueError("HOMER capture requires includePayload=true")
        return self


class SIPHeaderLogSpec(Model):
    enabled: bool = False


class SDPLogSpec(Model):
    enabled: bool = False


class ObservabilitySpec(Model):
    capture: HomerCaptureSpec = Field(default_factory=HomerCaptureSpec)
    sip_headers: SIPHeaderLogSpec = Field(default_factory=SIPHeaderLogSpec, alias="sipHeaders")
    sdp: SDPLogSpec = Field(default_factory=SDPLogSpec)


class AggressiveSbcPrivateContactFixSpec(Model):
    """Rewrite AsteriskPool Contact and recover ACK/BYE when SBCs replace private Contact with the edge address."""

    enabled: bool = True


class InDialogValidationFixSpec(Model):
    """Validate in-dialog requests against dialog state before deleting media or relaying."""

    enabled: bool = True


class SIPGatewayFixSpec(Model):
    aggressive_sbc_private_contact: AggressiveSbcPrivateContactFixSpec = Field(
        default_factory=AggressiveSbcPrivateContactFixSpec,
        alias="aggressiveSbcPrivateContact",
    )
    in_dialog_validation: InDialogValidationFixSpec = Field(
        default_factory=InDialogValidationFixSpec,
        alias="inDialogValidation",
    )


class DigestAuthentication(Model):
    username_secret_ref: SecretKeyRef = Field(alias="usernameSecretRef")
    password_secret_ref: SecretKeyRef = Field(alias="passwordSecretRef")
    realm: str | None = Field(default=None, min_length=1, max_length=253)


class TrunkOutboundAuthentication(Model):
    mode: Literal["None", "Digest"] = "None"
    digest: DigestAuthentication | None = None

    @model_validator(mode="after")
    def validate_digest(self) -> "TrunkOutboundAuthentication":
        if self.mode == "Digest" and not self.digest:
            raise ValueError("Digest authentication requires digest settings")
        if self.mode == "Digest" and self.digest and not self.digest.realm:
            raise ValueError("Digest authentication requires digest.realm")
        if self.mode == "None" and self.digest:
            raise ValueError("digest settings require mode Digest")
        return self


class TrunkInboundSpec(Model):
    allowed_source_cidrs: list[str] = Field(default_factory=list, alias="allowedSourceCidrs")
    dial_policy_ref: LocalReference | None = Field(default=None, alias="dialPolicyRef")

    @model_validator(mode="after")
    def validate_cidrs(self) -> "TrunkInboundSpec":
        for network in self.allowed_source_cidrs:
            ipaddress.ip_network(network, strict=False)
        if self.allowed_source_cidrs and not self.dial_policy_ref:
            raise ValueError("trusted inbound trunks require inbound.dialPolicyRef")
        return self


class TrunkOutboundSpec(Model):
    caller_id_secret_ref: SecretKeyRef | None = Field(default=None, alias="callerIdSecretRef")
    authentication: TrunkOutboundAuthentication = Field(default_factory=TrunkOutboundAuthentication)


class SIPTrunkSpec(Model):
    gateway_ref: LocalReference = Field(alias="gatewayRef")
    termination_uri: str = Field(alias="terminationUri", min_length=1)
    inbound: TrunkInboundSpec = Field(default_factory=TrunkInboundSpec)
    outbound: TrunkOutboundSpec = Field(default_factory=TrunkOutboundSpec)


class RouteMatch(Model):
    called_number: str = Field(alias="calledNumber", pattern=r"^[+0-9.*]+$", max_length=64)


class RouteTarget(Model):
    sip_user_ref: str | None = Field(default=None, alias="sipUserRef")
    asterisk_pool_ref: str | None = Field(default=None, alias="asteriskPoolRef")
    trunk_ref: str | None = Field(default=None, alias="trunkRef")
    extension: str | None = Field(default=None, pattern=r"^[0-9]+$")

    @model_validator(mode="after")
    def validate_target(self) -> "RouteTarget":
        if sum(bool(value) for value in (self.sip_user_ref, self.asterisk_pool_ref, self.trunk_ref)) != 1:
            raise ValueError("route target requires exactly one of sipUserRef, asteriskPoolRef, or trunkRef")
        if self.asterisk_pool_ref and not self.extension:
            raise ValueError("Asterisk pool route requires extension")
        return self


class CallRouteSpec(Model):
    gateway_ref: LocalReference = Field(alias="gatewayRef")
    scope_ref: LocalReference = Field(alias="scopeRef")
    priority: int = Field(default=1000, ge=0, le=1_000_000)
    match: RouteMatch
    target: RouteTarget


class CallScopeSpec(Model):
    gateway_ref: LocalReference = Field(alias="gatewayRef")


class DialPolicySpec(Model):
    gateway_ref: LocalReference = Field(alias="gatewayRef")
    scopes: list[LocalReference] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_unique_scopes(self) -> "DialPolicySpec":
        names = [item.name for item in self.scopes]
        if len(names) != len(set(names)):
            raise ValueError("DialPolicy scopes must be unique")
        return self


class VoicemailFallbackSpec(Model):
    enabled: bool = False
    timeout_seconds: int = Field(default=20, alias="timeoutSeconds", ge=1, le=120)
    on_busy: bool = Field(default=True, alias="onBusy")
    on_unavailable: bool = Field(default=True, alias="onUnavailable")
    on_no_answer: bool = Field(default=True, alias="onNoAnswer")

    @model_validator(mode="after")
    def validate_enabled_conditions(self) -> "VoicemailFallbackSpec":
        if self.enabled and not (self.on_busy or self.on_unavailable or self.on_no_answer):
            raise ValueError("enabled voicemail fallback requires at least one condition")
        return self


class VoicemailEmailSpec(Model):
    enabled: bool = False
    to: str | None = Field(default=None, min_length=3, max_length=253)
    from_address: str | None = Field(default=None, alias="from", min_length=3, max_length=253)
    provider: Literal["SendGrid"] = "SendGrid"
    api_key_secret_ref: SecretKeyRef | None = Field(default=None, alias="apiKeySecretRef")

    @model_validator(mode="after")
    def validate_email_settings(self) -> "VoicemailEmailSpec":
        if self.enabled and not (self.to and self.from_address and self.api_key_secret_ref):
            raise ValueError("enabled voicemail email requires to, from, and apiKeySecretRef")
        return self


class VoicemailMailboxSpec(Model):
    sip_user_ref: LocalReference = Field(alias="sipUserRef")
    asterisk_pool_ref: LocalReference = Field(alias="asteriskPoolRef")
    mailbox: str | None = Field(default=None, pattern=r"^[0-9]+$", max_length=20)
    email: VoicemailEmailSpec = Field(default_factory=VoicemailEmailSpec)
    fallback: VoicemailFallbackSpec = Field(default_factory=VoicemailFallbackSpec)


PORT_ENTRY_RE = re.compile(r"^(\d+)(?::(udp|tcp|all))?$", re.IGNORECASE)


def parse_gateway_port_entry(value: int | str) -> tuple[int, Literal["udp", "tcp", "all"]]:
    if isinstance(value, bool):
        raise ValueError("ports entries must be integers or strings like '5060:TCP'")
    if isinstance(value, int):
        port = value
        protocol: Literal["udp", "tcp", "all"] = "all"
    elif isinstance(value, str):
        match = PORT_ENTRY_RE.fullmatch(value.strip())
        if match is None:
            raise ValueError("ports entries must be integers or strings like '5060:TCP'")
        port = int(match.group(1))
        protocol = (match.group(2) or "all").lower()  # type: ignore[assignment]
    else:
        raise ValueError("ports entries must be integers or strings like '5060:TCP'")
    if port < 1 or port > 65535:
        raise ValueError("ports must be between 1 and 65535")
    return port, protocol


class SIPGatewaySpec(Model):
    replicas: int = Field(default=1, ge=1, le=32)
    image: str = Field(default=DEFAULT_KAMAILIO_IMAGE, min_length=1)
    database_secret_ref: DatabaseSecretRef = Field(alias="databaseSecretRef")
    network_profile_ref: LocalReference = Field(alias="networkProfileRef")
    media_relay_ref: LocalReference = Field(alias="mediaRelayRef")
    external_address: str | None = Field(default=None, alias="externalAddress", min_length=1)
    internal_address: str | None = Field(default=None, alias="internalAddress", min_length=1)
    transports: list[Literal["udp", "tcp"]] = Field(default_factory=lambda: ["udp", "tcp"], min_length=1, max_length=2)
    ports: list[int | str] = Field(default_factory=lambda: [5060], min_length=1, max_length=16)
    service: ServiceSpec = Field(default_factory=ServiceSpec)
    observability: ObservabilitySpec = Field(default_factory=ObservabilitySpec)
    fix: SIPGatewayFixSpec = Field(default_factory=SIPGatewayFixSpec)

    _validate_address = field_validator("external_address")(validate_external_address)
    _validate_internal_address = field_validator("internal_address")(validate_external_address)

    @field_validator("transports")
    @classmethod
    def validate_transports(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("transports must be unique")
        return value

    @field_validator("ports")
    @classmethod
    def validate_ports(cls, value: list[int | str]) -> list[int | str]:
        for entry in value:
            parse_gateway_port_entry(entry)
        return value

    @model_validator(mode="after")
    def validate_service(self) -> "SIPGatewaySpec":
        if self.service.type == "NodePort":
            raise ValueError("SIPGateway supports only ClusterIP and LoadBalancer Services")
        # Eagerly expand so duplicate bindings fail at validation time.
        self.listen_bindings()
        return self

    def listen_bindings(self) -> list[tuple[int, Literal["udp", "tcp"]]]:
        bindings: list[tuple[int, Literal["udp", "tcp"]]] = []
        seen: set[tuple[int, Literal["udp", "tcp"]]] = set()
        for entry in self.ports:
            port, protocol = parse_gateway_port_entry(entry)
            if protocol == "all":
                transports: list[Literal["udp", "tcp"]] = list(self.transports)
            else:
                transports = [protocol]
            for transport in transports:
                binding = (port, transport)
                if binding in seen:
                    raise ValueError(f"duplicate listen binding {transport.upper()}/{port}")
                seen.add(binding)
                bindings.append(binding)
        return bindings

    def listen_port_numbers(self) -> list[int]:
        ports: list[int] = []
        seen: set[int] = set()
        for port, _transport in self.listen_bindings():
            if port not in seen:
                seen.add(port)
                ports.append(port)
        return ports

    def uses_tcp(self) -> bool:
        return any(transport == "tcp" for _port, transport in self.listen_bindings())
