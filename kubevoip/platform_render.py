"""Render configuration for platform components."""

import hashlib
import json
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from kubevoip.models import AsteriskConfigOverlay, AsteriskPoolSpec, SIPGatewaySpec

TEMPLATE_DIR = Path(__file__).parent / "templates"
TEMPLATES = Environment(
    loader=FileSystemLoader(TEMPLATE_DIR),
    autoescape=False,
    keep_trailing_newline=True,
    trim_blocks=False,
    lstrip_blocks=False,
    undefined=StrictUndefined,
)


def stable_hash(values: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def render_template(name: str, **values: object) -> str:
    return TEMPLATES.get_template(name).render(**values)


def _ensure_trailing_newline(value: str) -> str:
    return value if value.endswith("\n") else f"{value}\n"


def apply_config_overlay(base: str, overlay: AsteriskConfigOverlay) -> str:
    if overlay.override is not None:
        return _ensure_trailing_newline(overlay.override)
    if overlay.extra:
        return _ensure_trailing_newline(base) + _ensure_trailing_newline(overlay.extra)
    return base


def render_worker_configs(spec: AsteriskPoolSpec, database: dict[str, str] | None = None) -> dict[str, str]:
    voicemail = spec.applications.voicemail
    configs = {
        "pjsip.conf": apply_config_overlay(render_template("asterisk/pjsip.conf.j2"), spec.pjsip),
        "extensions.conf": apply_config_overlay(
            render_template(
                "asterisk/extensions.conf.j2",
                echo_extension=spec.applications.echo_extension,
                voicemail=voicemail,
            ),
            spec.extensions,
        ),
        "rtp.conf": apply_config_overlay(render_template("asterisk/rtp.conf.j2"), spec.rtp),
        "logger.conf": render_template("asterisk/logger.conf.j2"),
    }
    if voicemail.enabled:
        if database is None:
            raise ValueError("voicemail rendering requires database settings")
        configs.update(
            {
                "res_odbc.conf": render_template("asterisk/res_odbc.conf.j2", database=database),
                "extconfig.conf": render_template("asterisk/extconfig.conf.j2"),
                "voicemail.conf": render_template("asterisk/voicemail.conf.j2"),
                "odbc.ini": render_template("asterisk/odbc.ini.j2", database=database),
            }
        )
    return configs


def kamailio_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def kamailio_define(value: str) -> str:
    return kamailio_string(value)


def render_kamailio_config(
    spec: SIPGatewaySpec,
    gateway_name: str,
    namespace: str,
    external_address: str,
    internal_address: str,
    relay_endpoints: list[str],
    external_address_aliases: list[str] | None = None,
    internal_address_aliases: list[str] | None = None,
    local_networks: list[str] | None = None,
) -> str:
    relay_sockets = " ".join(relay_endpoints)
    external_record_route = kamailio_string(external_address)
    internal_record_route = kamailio_string(internal_address)
    external_aliases = list(external_address_aliases or [])
    internal_aliases = list(internal_address_aliases or [])
    networks = list(local_networks or [])
    capture = spec.observability.capture
    capture_mode = {"transaction": "t", "dialog": "d"}[capture.capture_mode]
    if internal_address == external_address:
        record_route_line = "record_route();"
    else:

        def preset(outbound: str, inbound: str) -> str:
            line = f'record_route_preset("{outbound}:$Rp;r2=on", "{inbound}:$Rp;r2=on");'
            if not spec.uses_tcp():
                return line
            tcp_line = f'record_route_preset("{outbound}:$Rp;r2=on", "{inbound}:$Rp;transport=tcp;r2=on");'
            return f"if (proto == TCP) {{ {tcp_line} }} else {{ {line} }}"

        record_route_line = (
            f"if (isflagset(1)) {{ {preset(internal_record_route, external_record_route)} }} "
            f"else {{ {preset(external_record_route, internal_record_route)} }}"
        )
    sql_namespace = namespace.replace("'", "''")
    sql_gateway = gateway_name.replace("'", "''")
    trusted_query_prefix = (
        "select t.name, t.inbound_dial_policy_name "
        "from kubevoip_sip_trunk t "
        "join kubevoip_sip_trunk_cidr c on c.namespace=t.namespace and c.trunk_name=t.name "
        f"where t.namespace='{sql_namespace}' and t.gateway_name='{sql_gateway}' "
        "and c.cidr >>= '"
    )
    trusted_query_suffix = "'::inet order by t.name limit 1"
    caller_query_prefix = f"select dial_policy_name from kubevoip_sip_user where namespace='{sql_namespace}' and gateway_name='{sql_gateway}' and auth_username='"
    caller_query_suffix = "' limit 1"
    mwi_user_query_prefix = f"select mailbox from kubevoip_voicemail_mailbox where namespace='{sql_namespace}' and gateway_name='{sql_gateway}' and sip_auth_username='"
    mwi_user_query_suffix = "' limit 1"
    mwi_state_query_prefix = (
        "select vm.mailbox, "
        "coalesce(count(m.id) filter (where m.dir like '%/INBOX'),0), "
        "coalesce(count(m.id) filter (where m.dir like '%/Old'),0), "
        "coalesce(count(m.id) filter (where m.dir like '%/Urgent'),0) "
        "from kubevoip_voicemail_mailbox vm "
        "left join voicemessages m on m.mailboxuser=vm.mailbox and m.mailboxcontext='default' "
        f"where vm.namespace='{sql_namespace}' and vm.gateway_name='{sql_gateway}' and vm.sip_auth_username='"
    )
    mwi_state_query_suffix = "' group by vm.mailbox limit 1"
    mwi_contacts_query_prefix = "select contact from location where username='"
    mwi_contacts_query_suffix = f"' and (domain is null or domain='' or domain='{sql_gateway}') and expires > now() order by last_modified desc"
    route_query_prefix = (
        "select r.target_kind, r.target_ref, coalesce(r.target_extension,''), coalesce(r.target_host,''), "
        "coalesce(u.auth_username,''), coalesce(t.termination_uri,''), coalesce(t.outbound_caller_id,''), "
        "coalesce(t.digest_username,''), coalesce(t.digest_realm,''), coalesce(t.digest_ha1,''), "
        "coalesce(vm.mailbox,''), coalesce(vm.target_host,''), coalesce(vm.target_extension,''), "
        "coalesce(vm.fallback_timeout_seconds,0), coalesce(vm.fallback_on_busy,0), "
        "coalesce(vm.fallback_on_unavailable,0), coalesce(vm.fallback_on_no_answer,0) "
        "from kubevoip_dial_policy_scope d "
        "join kubevoip_call_route r on r.namespace=d.namespace and r.scope_name=d.scope_name "
        "left join kubevoip_sip_user u on r.target_kind='SIPUser' and u.namespace=r.namespace and u.name=r.target_ref "
        "left join kubevoip_sip_trunk t on r.target_kind='SIPTrunk' and t.namespace=r.namespace and t.name=r.target_ref "
        "left join kubevoip_voicemail_mailbox vm on r.target_kind='SIPUser' and vm.namespace=r.namespace and "
        "vm.gateway_name=r.gateway_name and vm.sip_user_name=r.target_ref and vm.fallback_enabled=1 "
        f"where d.namespace='{sql_namespace}' and d.policy_name='"
    )
    route_query_middle = f"' and r.gateway_name='{sql_gateway}' and (r.called_number='"
    route_query_suffix = "' or (right(r.called_number, 3)='...' and '"
    route_query_end = "' like left(r.called_number, length(r.called_number)-3) || '%')) order by d.position, r.priority, r.name limit 1"
    callee_store_query_prefix = f"insert into kubevoip_asterisk_callee (namespace, gateway_name, call_id, destination, expires_at) values ('{sql_namespace}', '{sql_gateway}', '"
    callee_store_query_middle = "', '"
    callee_store_query_suffix = "', now() + interval '2 hours') on conflict (namespace, gateway_name, call_id) do update set destination = excluded.destination, expires_at = excluded.expires_at"
    callee_lookup_query_prefix = f"select destination from kubevoip_asterisk_callee where namespace='{sql_namespace}' and gateway_name='{sql_gateway}' and call_id='"
    callee_lookup_query_suffix = "' and expires_at > now() limit 1"
    callee_delete_query_prefix = f"delete from kubevoip_asterisk_callee where namespace='{sql_namespace}' and gateway_name='{sql_gateway}' and call_id='"
    callee_delete_query_suffix = "'"
    callee_update_dest_prefix = "update kubevoip_asterisk_callee set destination='"
    callee_update_dest_middle = f"', expires_at = now() + interval '2 hours' where namespace='{sql_namespace}' and gateway_name='{sql_gateway}' and call_id='"
    callee_update_dest_suffix = "'"
    dialog_store_query_prefix = f"insert into kubevoip_dialog (namespace, gateway_name, call_id, from_tag, to_tag, downstream_uri, expires_at) values ('{sql_namespace}', '{sql_gateway}', '"
    dialog_store_query_middle_call_id = "', '"
    dialog_store_query_middle_from_tag = "', null, '"
    dialog_store_query_suffix = (
        "', now() + interval '2 hours') "
        "on conflict (namespace, gateway_name, call_id) do update set "
        "from_tag = excluded.from_tag, downstream_uri = excluded.downstream_uri, "
        "expires_at = excluded.expires_at"
    )
    dialog_lookup_query_prefix = f"select from_tag, coalesce(to_tag,''), downstream_uri from kubevoip_dialog where namespace='{sql_namespace}' and gateway_name='{sql_gateway}' and call_id='"
    dialog_lookup_query_suffix = "' and expires_at > now() limit 1"
    dialog_update_to_tag_prefix = "update kubevoip_dialog set to_tag='"
    dialog_update_to_tag_middle = f"', expires_at = now() + interval '2 hours' where namespace='{sql_namespace}' and gateway_name='{sql_gateway}' and call_id='"
    dialog_update_to_tag_suffix = "' and (to_tag is null or to_tag='')"
    dialog_delete_query_prefix = f"delete from kubevoip_dialog where namespace='{sql_namespace}' and gateway_name='{sql_gateway}' and call_id='"
    dialog_delete_query_suffix = "'"
    dialog_update_downstream_prefix = "update kubevoip_dialog set downstream_uri='"
    dialog_update_downstream_middle = f"', expires_at = now() + interval '2 hours' where namespace='{sql_namespace}' and gateway_name='{sql_gateway}' and call_id='"
    dialog_update_downstream_suffix = "'"
    dialog_purge_query = "delete from kubevoip_dialog where expires_at < now()"
    callee_purge_query = "delete from kubevoip_asterisk_callee where expires_at < now()"
    return render_template(
        "kamailio.cfg.j2",
        external_address=external_address,
        internal_address=internal_address,
        external_address_aliases=external_aliases,
        internal_address_aliases=internal_aliases,
        local_networks=networks,
        auth_realm=gateway_name,
        listen_bindings=spec.listen_bindings(),
        listen_ports=spec.listen_port_numbers(),
        relay_sockets=relay_sockets,
        namespace=kamailio_string(namespace),
        gateway_name=kamailio_string(gateway_name),
        capture=capture,
        sip_headers=spec.observability.sip_headers,
        sdp=spec.observability.sdp,
        aggressive_sbc_private_contact=spec.fix.aggressive_sbc_private_contact.enabled,
        in_dialog_validation=spec.fix.in_dialog_validation.enabled,
        capture_mode=capture_mode,
        hep_destination=f"sip:{kamailio_define(capture.hep_address)}:{capture.hep_port}",
        record_route_line=record_route_line,
        trusted_query_prefix=trusted_query_prefix,
        trusted_query_suffix=trusted_query_suffix,
        caller_query_prefix=caller_query_prefix,
        caller_query_suffix=caller_query_suffix,
        mwi_user_query_prefix=mwi_user_query_prefix,
        mwi_user_query_suffix=mwi_user_query_suffix,
        mwi_state_query_prefix=mwi_state_query_prefix,
        mwi_state_query_suffix=mwi_state_query_suffix,
        mwi_contacts_query_prefix=mwi_contacts_query_prefix,
        mwi_contacts_query_suffix=mwi_contacts_query_suffix,
        route_query_prefix=route_query_prefix,
        route_query_middle=route_query_middle,
        route_query_suffix=route_query_suffix,
        route_query_end=route_query_end,
        callee_store_query_prefix=callee_store_query_prefix,
        callee_store_query_middle=callee_store_query_middle,
        callee_store_query_suffix=callee_store_query_suffix,
        callee_lookup_query_prefix=callee_lookup_query_prefix,
        callee_lookup_query_suffix=callee_lookup_query_suffix,
        callee_delete_query_prefix=callee_delete_query_prefix,
        callee_delete_query_suffix=callee_delete_query_suffix,
        callee_update_dest_prefix=callee_update_dest_prefix,
        callee_update_dest_middle=callee_update_dest_middle,
        callee_update_dest_suffix=callee_update_dest_suffix,
        dialog_store_query_prefix=dialog_store_query_prefix,
        dialog_store_query_middle_call_id=dialog_store_query_middle_call_id,
        dialog_store_query_middle_from_tag=dialog_store_query_middle_from_tag,
        dialog_store_query_suffix=dialog_store_query_suffix,
        dialog_lookup_query_prefix=dialog_lookup_query_prefix,
        dialog_lookup_query_suffix=dialog_lookup_query_suffix,
        dialog_update_to_tag_prefix=dialog_update_to_tag_prefix,
        dialog_update_to_tag_middle=dialog_update_to_tag_middle,
        dialog_update_to_tag_suffix=dialog_update_to_tag_suffix,
        dialog_delete_query_prefix=dialog_delete_query_prefix,
        dialog_delete_query_suffix=dialog_delete_query_suffix,
        dialog_update_downstream_prefix=dialog_update_downstream_prefix,
        dialog_update_downstream_middle=dialog_update_downstream_middle,
        dialog_update_downstream_suffix=dialog_update_downstream_suffix,
        dialog_purge_query=dialog_purge_query,
        callee_purge_query=callee_purge_query,
    )
