import base64

from kubevoip.models import AsteriskPoolSpec, MediaRelaySpec, SIPGatewaySpec
from kubevoip.platform_controller import resolve_external_address
from kubevoip.platform_resources import (
    build_asterisk_pool_resources,
    build_gateway_resources,
    build_gateway_service,
    build_media_relay_resources,
    build_media_relay_services,
    partition_range,
)

OWNER = {
    "apiVersion": "kubevoip.com/v1alpha1",
    "kind": "MediaRelay",
    "metadata": {"name": "home", "namespace": "test", "uid": "uid"},
}


def test_partition_range_is_complete_and_non_overlapping():
    assert partition_range(20000, 20004, 2) == [(20000, 20002), (20003, 20004)]


def test_external_address_precedence():
    assert resolve_external_address("replica", "component", "profile", "service") == (
        "replica",
        "ReplicaOverride",
    )
    assert resolve_external_address(None, "component", "profile", "service") == (
        "component",
        "ComponentOverride",
    )
    assert resolve_external_address(None, None, "profile", "service") == ("profile", "NetworkProfile")
    assert resolve_external_address(None, None, None, "service") == ("service", "Service")


def test_media_relay_builds_stable_service_per_replica():
    spec = MediaRelaySpec.model_validate(
        {
            "replicas": 2,
            "networkProfileRef": {"name": "public"},
            "media": {"start": 20000, "end": 20003},
        }
    )
    resources = build_media_relay_resources(
        "home",
        "test",
        OWNER,
        spec,
        ["one.example", "two.example"],
        [["198.51.100.10"], ["203.0.113.20"]],
    )
    services = [item for item in resources if item["kind"] == "Service"]
    deployments = [item for item in resources if item["kind"] == "Deployment"]
    assert [item["metadata"]["name"] for item in services] == ["home-rtpengine-0", "home-rtpengine-1"]
    assert [port["port"] for port in services[0]["spec"]["ports"]] == [2223, 20000, 20001]
    args0 = deployments[0]["spec"]["template"]["spec"]["containers"][0]["args"][0]
    assert "--table=-1" in args0
    assert "--log-stderr" in args0
    assert "--log-level=6" in args0
    assert "--split-logs" in args0
    assert '--interface="internal/$POD_IP"' in args0
    assert '--interface="external/$POD_IP!198.51.100.10"' in args0
    assert "getent" not in args0
    assert "advertised_ips=198.51.100.10" in args0
    assert "kubevoip_rtp_event" in args0
    assert deployments[0]["spec"]["template"]["metadata"]["annotations"]["kubevoip.com/advertised-ips"] == "198.51.100.10"


def test_media_relay_uses_round_robin_interfaces_for_multiple_advertised_ips():
    spec = MediaRelaySpec.model_validate(
        {
            "replicas": 1,
            "networkProfileRef": {"name": "public"},
            "media": {"start": 20000, "end": 20003},
        }
    )
    resources = build_media_relay_resources(
        "home",
        "test",
        OWNER,
        spec,
        ["rtp.example.com"],
        [["198.51.100.10", "203.0.113.20", "203.0.113.30"]],
    )
    deployment = [item for item in resources if item["kind"] == "Deployment"][0]
    args = deployment["spec"]["template"]["spec"]["containers"][0]["args"][0]
    assert '--interface="external:0/$POD_IP!198.51.100.10"' in args
    assert '--interface="external:1/$POD_IP!203.0.113.20"' in args
    assert '--interface="external:2/$POD_IP!203.0.113.30"' in args
    assert '--interface="external/$POD_IP!' not in args
    assert (
        deployment["spec"]["template"]["metadata"]["annotations"]["kubevoip.com/advertised-ips"]
        == "198.51.100.10,203.0.113.20,203.0.113.30"
    )


def test_media_relay_prefers_spreading_replicas_across_nodes():
    spec = MediaRelaySpec.model_validate(
        {
            "replicas": 2,
            "networkProfileRef": {"name": "public"},
            "media": {"start": 20000, "end": 20003},
        }
    )
    resources = build_media_relay_resources(
        "home",
        "test",
        OWNER,
        spec,
        ["one.example", "two.example"],
        [["198.51.100.10"], ["203.0.113.20"]],
    )
    deployments = [item for item in resources if item["kind"] == "Deployment"]
    terms = [
        item["spec"]["template"]["spec"]["affinity"]["podAntiAffinity"]["preferredDuringSchedulingIgnoredDuringExecution"][0]
        for item in deployments
    ]
    assert [term["weight"] for term in terms] == [100, 100]
    assert all(term["podAffinityTerm"]["topologyKey"] == "kubernetes.io/hostname" for term in terms)
    assert all(
        term["podAffinityTerm"]["labelSelector"]["matchLabels"]
        == {
            "app.kubernetes.io/name": "rtpengine",
            "app.kubernetes.io/managed-by": "kubevoip",
            "app.kubernetes.io/part-of": "kubevoip",
        }
        for term in terms
    )


def test_media_relay_services_can_be_built_before_addresses_resolve():
    spec = MediaRelaySpec.model_validate(
        {
            "replicas": 2,
            "networkProfileRef": {"name": "public"},
            "media": {"start": 20000, "end": 20003},
            "network": {"service": {"type": "LoadBalancer"}},
        }
    )
    services = build_media_relay_services("home", "test", OWNER, spec)
    assert [item["metadata"]["name"] for item in services] == [
        "home-rtpengine-0",
        "home-rtpengine-1",
    ]
    assert all(item["spec"]["type"] == "LoadBalancer" for item in services)


def test_gateway_service_can_be_built_before_address_resolves():
    owner = {**OWNER, "kind": "SIPGateway"}
    spec = SIPGatewaySpec.model_validate(
        {
            "databaseSecretRef": {"name": "db"},
            "networkProfileRef": {"name": "public"},
            "mediaRelayRef": {"name": "home"},
            "service": {"type": "LoadBalancer"},
        }
    )
    service = build_gateway_service("home", "test", owner, spec)
    assert service["metadata"]["name"] == "home-sip-gateway"
    assert service["spec"]["type"] == "LoadBalancer"


def test_gateway_service_exposes_configured_transports_and_ports():
    owner = {**OWNER, "kind": "SIPGateway"}
    base = {
        "databaseSecretRef": {"name": "db"},
        "networkProfileRef": {"name": "public"},
        "mediaRelayRef": {"name": "home"},
    }
    service = build_gateway_service("home", "test", owner, SIPGatewaySpec.model_validate(base))
    assert service["spec"]["ports"] == [
        {"name": "sip-udp-5060", "port": 5060, "protocol": "UDP"},
        {"name": "sip-tcp-5060", "port": 5060, "protocol": "TCP"},
    ]
    service = build_gateway_service(
        "home",
        "test",
        owner,
        SIPGatewaySpec.model_validate({**base, "transports": ["udp"], "ports": [5060, 5080]}),
    )
    assert service["spec"]["ports"] == [
        {"name": "sip-udp-5060", "port": 5060, "protocol": "UDP"},
        {"name": "sip-udp-5080", "port": 5080, "protocol": "UDP"},
    ]
    service = build_gateway_service(
        "home",
        "test",
        owner,
        SIPGatewaySpec.model_validate(
            {**base, "ports": [5060, "5061:TCP", "5062:ALL", "5063:UDP"]}
        ),
    )
    assert service["spec"]["ports"] == [
        {"name": "sip-udp-5060", "port": 5060, "protocol": "UDP"},
        {"name": "sip-tcp-5060", "port": 5060, "protocol": "TCP"},
        {"name": "sip-tcp-5061", "port": 5061, "protocol": "TCP"},
        {"name": "sip-udp-5062", "port": 5062, "protocol": "UDP"},
        {"name": "sip-tcp-5062", "port": 5062, "protocol": "TCP"},
        {"name": "sip-udp-5063", "port": 5063, "protocol": "UDP"},
    ]


def test_gateway_deployment_exposes_container_ports_for_bindings():
    owner = {**OWNER, "kind": "SIPGateway"}
    spec = SIPGatewaySpec.model_validate(
        {
            "databaseSecretRef": {"name": "db"},
            "networkProfileRef": {"name": "public"},
            "mediaRelayRef": {"name": "home"},
            "transports": ["udp"],
            "ports": [5060, "5061:TCP"],
        }
    )
    resources = build_gateway_resources("home", "test", owner, spec, "198.51.100.10", "10.0.0.10", ["udp:rtpengine:2223"])
    deployment = next(item for item in resources if item["kind"] == "Deployment")
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    assert container["ports"] == [
        {"name": "sip-udp-5060", "containerPort": 5060, "protocol": "UDP"},
        {"name": "sip-tcp-5061", "containerPort": 5061, "protocol": "TCP"},
    ]


def test_gateway_resources_do_not_mount_trunk_secrets():
    owner = {**OWNER, "kind": "SIPGateway"}
    spec = SIPGatewaySpec.model_validate(
        {
            "databaseSecretRef": {"name": "db"},
            "networkProfileRef": {"name": "public"},
            "mediaRelayRef": {"name": "home"},
        }
    )
    resources = build_gateway_resources(
        "home",
        "test",
        owner,
        spec,
        "sip.example.com",
        "sip.example.com",
        ["udp:rtpengine:2223"],
        external_address_aliases=["198.51.100.10", "203.0.113.20"],
        internal_address_aliases=["198.51.100.10", "203.0.113.20"],
    )

    config = next(item for item in resources if item["kind"] == "ConfigMap")["data"]["kamailio.cfg"]
    deployment = next(item for item in resources if item["kind"] == "Deployment")
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    assert '#!define ADVERTISED_ADDR "sip.example.com"' in config
    assert "alias=198.51.100.10:5060" in config
    assert "alias=203.0.113.20:5060" in config
    assert deployment["spec"]["template"]["metadata"]["annotations"]["kubevoip.com/advertised-ips"] == (
        "198.51.100.10,203.0.113.20"
    )
    assert "provider-auth" not in config
    assert "caller-id" not in config
    assert "env" not in container
    assert container["envFrom"] == [{"secretRef": {"name": "db"}}]


def test_gateway_resources_embed_local_networks_in_config_hash():
    owner = {**OWNER, "kind": "SIPGateway"}
    spec = SIPGatewaySpec.model_validate(
        {
            "databaseSecretRef": {"name": "db"},
            "networkProfileRef": {"name": "public"},
            "mediaRelayRef": {"name": "home"},
        }
    )
    without_networks = build_gateway_resources(
        "home",
        "test",
        owner,
        spec,
        "198.51.100.10",
        "10.0.0.10",
        ["udp:rtpengine:2223"],
    )
    with_networks = build_gateway_resources(
        "home",
        "test",
        owner,
        spec,
        "198.51.100.10",
        "10.0.0.10",
        ["udp:rtpengine:2223"],
        local_networks=["10.0.0.0/8"],
    )

    config = next(item for item in with_networks if item["kind"] == "ConfigMap")["data"]["kamailio.cfg"]
    hash_without = next(item for item in without_networks if item["kind"] == "Deployment")["spec"]["template"]["metadata"]["annotations"][
        "kubevoip.com/config-hash"
    ]
    hash_with = next(item for item in with_networks if item["kind"] == "Deployment")["spec"]["template"]["metadata"]["annotations"][
        "kubevoip.com/config-hash"
    ]
    assert 'ip_is_in_subnet("$si", "10.0.0.0/8")' in config
    assert hash_without != hash_with


def test_asterisk_pool_uses_private_service_and_headless_identity():
    owner = {**OWNER, "kind": "AsteriskPool"}
    resources = build_asterisk_pool_resources("apps", "test", owner, AsteriskPoolSpec(replicas=2))
    services = {item["metadata"]["name"]: item for item in resources if item["kind"] == "Service"}
    statefulset = next(item for item in resources if item["kind"] == "StatefulSet")
    assert services["apps-asterisk-pool"]["spec"]["type"] == "ClusterIP"
    assert services["apps-asterisk-pool-headless"]["spec"]["clusterIP"] == "None"
    assert statefulset["spec"]["serviceName"] == "apps-asterisk-pool-headless"
    assert statefulset["spec"]["replicas"] == 2
    assert "kubevoip.com/config-hash" in statefulset["spec"]["template"]["metadata"]["annotations"]
    secret = next(item for item in resources if item["kind"] == "Secret")
    assert "logger.conf" in secret["data"]
    mounted = {
        mount["subPath"]
        for mount in statefulset["spec"]["template"]["spec"]["containers"][0]["volumeMounts"]
    }
    assert "logger.conf" in mounted


def test_asterisk_pool_mounts_voicemail_odbc_config():
    owner = {**OWNER, "kind": "AsteriskPool"}
    spec = AsteriskPoolSpec.model_validate(
        {
            "databaseSecretRef": {"name": "db"},
            "applications": {"voicemail": {"enabled": True}},
        }
    )
    resources = build_asterisk_pool_resources(
        "apps",
        "test",
        owner,
        spec,
        {"host": "postgres.test.svc", "port": "5432", "dbname": "kubevoip", "user": "app", "password": "secret"},
    )
    secret = next(item for item in resources if item["kind"] == "Secret")
    statefulset = next(item for item in resources if item["kind"] == "StatefulSet")
    container = statefulset["spec"]["template"]["spec"]["containers"][0]
    mounts = container["volumeMounts"]

    assert "res_odbc.conf" in secret["data"]
    assert "voicemail.conf" in secret["data"]
    assert any(mount["subPath"] == "odbc.ini" and mount["mountPath"] == "/etc/odbc.ini" for mount in mounts)
    assert any(mount["subPath"] == "voicemail.conf" and mount["mountPath"] == "/etc/asterisk/voicemail.conf" for mount in mounts)
    assert container["envFrom"] == [{"secretRef": {"name": "db"}}]
    assert {"name": "POD_NAMESPACE", "valueFrom": {"fieldRef": {"fieldPath": "metadata.namespace"}}} in container["env"]
    assert {"name": "POD_IP", "valueFrom": {"fieldRef": {"fieldPath": "status.podIP"}}} in container["env"]


def test_asterisk_pool_secret_applies_config_overlays():
    owner = {**OWNER, "kind": "AsteriskPool"}
    spec = AsteriskPoolSpec.model_validate(
        {
            "extensions": {"extra": "exten => 601,1,Hangup()"},
            "pjsip": {"override": "[custom]\ntype=endpoint\n"},
        }
    )
    resources = build_asterisk_pool_resources("apps", "test", owner, spec)
    secret = next(item for item in resources if item["kind"] == "Secret")
    extensions = base64.b64decode(secret["data"]["extensions.conf"]).decode()
    pjsip = base64.b64decode(secret["data"]["pjsip.conf"]).decode()
    rtp = base64.b64decode(secret["data"]["rtp.conf"]).decode()

    assert "exten => 600,1,Answer()" in extensions
    assert "exten => 601,1,Hangup()" in extensions
    assert pjsip == "[custom]\ntype=endpoint\n"
    assert "rtpstart=10000" in rtp


def test_asterisk_pool_passes_env_and_env_from_to_container():
    owner = {**OWNER, "kind": "AsteriskPool"}
    spec = AsteriskPoolSpec.model_validate(
        {
            "databaseSecretRef": {"name": "db"},
            "applications": {"voicemail": {"enabled": True}},
            "env": [
                {"name": "LOG_LEVEL", "value": "debug"},
                {"name": "API_TOKEN", "valueFrom": {"secretKeyRef": {"name": "api", "key": "token"}}},
            ],
            "envFrom": [{"configMapRef": {"name": "app-config"}}],
        }
    )
    resources = build_asterisk_pool_resources(
        "apps",
        "test",
        owner,
        spec,
        {"host": "postgres.test.svc", "port": "5432", "dbname": "kubevoip", "user": "app", "password": "secret"},
    )
    container = next(item for item in resources if item["kind"] == "StatefulSet")["spec"]["template"]["spec"]["containers"][0]

    assert container["env"][:2] == [
        {"name": "POD_NAMESPACE", "valueFrom": {"fieldRef": {"fieldPath": "metadata.namespace"}}},
        {"name": "POD_IP", "valueFrom": {"fieldRef": {"fieldPath": "status.podIP"}}},
    ]
    assert {"name": "LOG_LEVEL", "value": "debug"} in container["env"]
    assert {"name": "API_TOKEN", "valueFrom": {"secretKeyRef": {"name": "api", "key": "token"}}} in container["env"]
    assert container["envFrom"] == [
        {"secretRef": {"name": "db"}},
        {"configMapRef": {"name": "app-config"}},
    ]


def test_asterisk_pool_applies_service_annotations():
    owner = {**OWNER, "kind": "AsteriskPool"}
    spec = AsteriskPoolSpec.model_validate(
        {
            "service": {
                "annotations": {
                    "external-dns.alpha.kubernetes.io/hostname": "apps.example.com",
                    "kubevoip.com/example": "pool",
                }
            }
        }
    )
    resources = build_asterisk_pool_resources("apps", "test", owner, spec)
    services = {item["metadata"]["name"]: item for item in resources if item["kind"] == "Service"}

    assert services["apps-asterisk-pool"]["metadata"]["annotations"] == {
        "external-dns.alpha.kubernetes.io/hostname": "apps.example.com",
        "kubevoip.com/example": "pool",
    }
    assert "annotations" not in services["apps-asterisk-pool-headless"]["metadata"]


def test_asterisk_pool_appends_extra_volumes_and_mounts():
    from kubernetes.client import V1VolumeMount

    owner = {**OWNER, "kind": "AsteriskPool"}
    spec = AsteriskPoolSpec.model_validate(
        {
            "extraVolumes": [{"name": "agi-scripts", "configMap": {"name": "agi-scripts"}}],
            "extraVolumeMounts": [
                {
                    "name": "agi-scripts",
                    "mountPath": "/var/lib/asterisk/agi-bin/resolve.agi",
                    "subPath": "resolve.agi",
                    "readOnly": True,
                }
            ],
        }
    )
    resources = build_asterisk_pool_resources("apps", "test", owner, spec)
    pod_spec = next(item for item in resources if item["kind"] == "StatefulSet")["spec"]["template"]["spec"]
    volumes = pod_spec["volumes"]
    mounts = pod_spec["containers"][0]["volumeMounts"]

    assert volumes[0] == {"name": "config", "secret": {"secretName": "apps-asterisk-pool-config"}}
    assert volumes[-1] == {"name": "agi-scripts", "configMap": {"name": "agi-scripts"}}
    assert all(mount["name"] == "config" for mount in mounts[:-1])
    assert mounts[-1] == {
        "name": "agi-scripts",
        "mountPath": "/var/lib/asterisk/agi-bin/resolve.agi",
        "subPath": "resolve.agi",
        "readOnly": True,
    }
    assert set(mounts[-1]).issubset(set(V1VolumeMount.attribute_map.values()))
