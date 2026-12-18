"""Command-line entry point.

Modes:
- --dry-run: validate inputs and print advertiseData only.
- --start-bds: start BDS, query its pong, print advertiseData, stop.
- --serial-port COMx (hosting): full flow -- prerequisite checks,
  BDS download/configure/start, RakNet pong, advertiseData, ESP32
  link, LDN session (advertisement + join auth), UDP relay to the
  local BDS, status display, and cleanup on Ctrl+C.

prod.keys contents and secret material are never logged. Secrets are
assembled in memory only (see secrets.py).
"""

from __future__ import annotations

from .logmsg import localized

import argparse
import logging
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .advertise import AdvertiseParams, build_advertise_data, parse_nsa_id
from .bds import BedrockServer, configure_bds, ensure_bds
from .constants import DEFAULT_BDS_VERSION, DEFAULT_PORT, format_mac
from .esp_link import Esp32Link, SerialTransport
from .raknet import ServerInfo, query_server_info
from .relay import UdpRelay
from .secrets import SecretsError, assemble_secrets
from .session import LdnSession


class CliError(RuntimeError):
    """User-facing error with a remedy hint."""

_MESSAGES = {
    "ja": {
        "err_nsa": "NSA IDは16桁の16進数で指定してください（例: --nsa-id 0123456789abcdef）。取得方法はREADME参照。",
        "err_prod_keys": "prod.keysが見つかりません: {path}\n自分のSwitch 1から用意したprod.keysのパスを指定してください。",
        "err_world": "ワールドフォルダが見つかりません: {path}\nbedROP / bedROPldnリリースから取得したワールドフォルダを指定してください。",
        "err_world_required": "ホスティングには--world-dirが必要です（bedROP / bedROPldnリリースのワールドフォルダ）。",
        "err_serial_required": "ホスティングには--serial-portが必要です（例: --serial-port COM5）。",
        "step_bds": "[1/5] BDSを準備しています…",
        "err_bds_no_response": "BDSが応答しません（30秒待ちました）。BDSのログで「Server started.」まで進んでいるか、ポート{port}が他のプロセスに使われていないか確認してください。なおTRANSPORT TYPE ERRORの表示はtransport=raknet時の既知の警告で、それ自体は異常ではありません。",
        "step_esp32": "[2/5] ESP32に接続しています（{port}）…",
        "err_pyserial": "pyserialが未インストールです。`pip install pyserial`を実行してください。",
        "err_serial_open": "シリアルポート{port}を開けません: {exc}\nESP32がネイティブUSB側で接続されているか、ポート番号が正しいか確認してください。",
        "joined": "      参加: {name} ({mac}, {ip})",
        "left": "      離脱: {mac}",
        "step_session": "[3/5] LDNセッションを開始しています…",
        "err_esp32_no_response": "ESP32から応答がありません。ファームウェア（0.2.0-bedrop）が書き込まれているか確認してください。",
        "step_relay": "[4/5] UDP中継を開始しています…",
        "err_udp_bind": "ESP32のUDP bindに失敗しました (status {status})",
        "step_hosting": "[5/5] ホスティング中。Switch 2のMinecraftでLocal Wirelessを開き、ワールドに参加してください。",
        "stop_hint": "      終了はCtrl+C。",
        "stopping": "終了しています…",
    },
    "en": {
        "err_nsa": "Specify the NSA ID as 16 hex digits (e.g. --nsa-id 0123456789abcdef). See the README for how to get it.",
        "err_prod_keys": "prod.keys not found: {path}\nSpecify the path to prod.keys from your own Switch 1.",
        "err_world": "World folder not found: {path}\nSpecify the world folder obtained from the bedROP / bedROPldn release.",
        "err_world_required": "Hosting needs --world-dir (the world folder from the bedROP / bedROPldn release).",
        "err_serial_required": "Hosting needs --serial-port (e.g. --serial-port COM5).",
        "step_bds": "[1/5] Preparing BDS…",
        "err_bds_no_response": "BDS did not respond (waited 30 s). Check whether the BDS log reached \"Server started.\" and whether port {port} is used by another process. The TRANSPORT TYPE ERROR line is a known warning with transport=raknet and is not itself a problem.",
        "step_esp32": "[2/5] Connecting to the ESP32 ({port})…",
        "err_pyserial": "pyserial is not installed. Run `pip install pyserial`.",
        "err_serial_open": "Could not open serial port {port}: {exc}\nCheck that the ESP32 is connected via the native USB socket and that the port number is correct.",
        "joined": "      Joined: {name} ({mac}, {ip})",
        "left": "      Left: {mac}",
        "step_session": "[3/5] Starting the LDN session…",
        "err_esp32_no_response": "No response from the ESP32. Check that the firmware (0.2.0-bedrop) is flashed.",
        "step_relay": "[4/5] Starting the UDP relay…",
        "err_udp_bind": "ESP32 UDP bind failed (status {status})",
        "step_hosting": "[5/5] Hosting. Open Local Wireless in Minecraft on the Switch 2 and join the world.",
        "stop_hint": "      Press Ctrl+C to stop.",
        "stopping": "Stopping…",
    },
    "es": {
        "err_nsa": "Especifica el NSA ID como 16 dígitos hexadecimales (p. ej. --nsa-id 0123456789abcdef). Consulta el README para obtenerlo.",
        "err_prod_keys": "prod.keys no encontrado: {path}\nEspecifica la ruta de prod.keys de tu propia Switch 1.",
        "err_world": "Carpeta del mundo no encontrada: {path}\nEspecifica la carpeta del mundo obtenida de la versión de bedROP / bedROPldn.",
        "err_world_required": "El alojamiento necesita --world-dir (la carpeta del mundo de la versión de bedROP / bedROPldn).",
        "err_serial_required": "El alojamiento necesita --serial-port (p. ej. --serial-port COM5).",
        "step_bds": "[1/5] Preparando BDS…",
        "err_bds_no_response": "BDS no respondió (espera de 30 s). Comprueba si el registro de BDS llegó a \"Server started.\" y si el puerto {port} está usado por otro proceso. La línea TRANSPORT TYPE ERROR es un aviso conocido con transport=raknet y no es un problema en sí.",
        "step_esp32": "[2/5] Conectando con el ESP32 ({port})…",
        "err_pyserial": "pyserial no está instalado. Ejecuta `pip install pyserial`.",
        "err_serial_open": "No se pudo abrir el puerto serie {port}: {exc}\nComprueba que el ESP32 está conectado por el conector USB nativo y que el número de puerto es correcto.",
        "joined": "      Se unió: {name} ({mac}, {ip})",
        "left": "      Salió: {mac}",
        "step_session": "[3/5] Iniciando la sesión LDN…",
        "err_esp32_no_response": "Sin respuesta del ESP32. Comprueba que el firmware (0.2.0-bedrop) está grabado.",
        "step_relay": "[4/5] Iniciando el relé UDP…",
        "err_udp_bind": "El bind UDP del ESP32 falló (status {status})",
        "step_hosting": "[5/5] Alojando. Abre Local Wireless en Minecraft en la Switch 2 y únete al mundo.",
        "stop_hint": "      Pulsa Ctrl+C para detener.",
        "stopping": "Deteniendo…",
    },
    "pt": {
        "err_nsa": "Especifique o NSA ID como 16 dígitos hexadecimais (ex.: --nsa-id 0123456789abcdef). Consulte o README para obtê-lo.",
        "err_prod_keys": "prod.keys não encontrado: {path}\nEspecifique o caminho do prod.keys do seu próprio Switch 1.",
        "err_world": "Pasta do mundo não encontrada: {path}\nEspecifique a pasta do mundo obtida da versão do bedROP / bedROPldn.",
        "err_world_required": "A hospedagem precisa de --world-dir (a pasta do mundo da versão do bedROP / bedROPldn).",
        "err_serial_required": "A hospedagem precisa de --serial-port (ex.: --serial-port COM5).",
        "step_bds": "[1/5] Preparando o BDS…",
        "err_bds_no_response": "O BDS não respondeu (espera de 30 s). Verifique se o log do BDS chegou a \"Server started.\" e se a porta {port} está sendo usada por outro processo. A linha TRANSPORT TYPE ERROR é um aviso conhecido com transport=raknet e não é um problema por si só.",
        "step_esp32": "[2/5] Conectando ao ESP32 ({port})…",
        "err_pyserial": "pyserial não está instalado. Execute `pip install pyserial`.",
        "err_serial_open": "Não foi possível abrir a porta serial {port}: {exc}\nVerifique se o ESP32 está conectado pelo conector USB nativo e se o número da porta está correto.",
        "joined": "      Entrou: {name} ({mac}, {ip})",
        "left": "      Saiu: {mac}",
        "step_session": "[3/5] Iniciando a sessão LDN…",
        "err_esp32_no_response": "Sem resposta do ESP32. Verifique se o firmware (0.2.0-bedrop) está gravado.",
        "step_relay": "[4/5] Iniciando o relé UDP…",
        "err_udp_bind": "O bind UDP do ESP32 falhou (status {status})",
        "step_hosting": "[5/5] Hospedando. Abra Local Wireless no Minecraft no Switch 2 e entre no mundo.",
        "stop_hint": "      Pressione Ctrl+C para parar.",
        "stopping": "Parando…",
    },
}


def _msg(lang, key: str, **kwargs) -> str:
    # lang may be a code or a zero-arg callable returning one, so
    # the GUI can switch language mid-run and log lines follow.
    code = lang() if callable(lang) else lang
    return localized(_MESSAGES, code, key, **kwargs)



@dataclass
class HostDeps:
    """Injectable dependencies (tests substitute mocks)."""

    ensure_bds: Callable = ensure_bds
    configure_bds: Callable = configure_bds
    server_factory: Callable = BedrockServer
    query_info: Callable = query_server_info
    assemble_secrets: Callable = assemble_secrets
    transport_factory: Callable = SerialTransport
    link_factory: Callable = Esp32Link
    session_factory: Callable = LdnSession
    relay_factory: Callable = UdpRelay
    wait: Callable[[], None] = field(
        default_factory=lambda: (lambda: time.sleep(0.5)))
    print_fn: Callable[..., None] = print
    # UI language code, or callable returning it (GUI
    # passes a getter so log lines follow switches).
    lang: object = "ja"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bedrop-host",
        description="Windows host for the ESP32-S3 / S2 Mini bedROP LDN host",
    )
    parser.add_argument("--nsa-id", required=True,
                        help="friend's NSA ID, 16 hex digits (user-supplied)")
    parser.add_argument("--prod-keys", required=True, type=Path,
                        help="path to your own Switch 1 prod.keys (never logged)")
    parser.add_argument("--world-dir", type=Path,
                        help="user-supplied world folder to install into BDS")
    parser.add_argument("--server-dir", type=Path, default=Path("server"),
                        help="BDS install directory (default: ./server)")
    parser.add_argument("--world-name", default="BedrockLDN World")
    parser.add_argument("--host-name", default="BedrockLDN")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--bds-version", default=DEFAULT_BDS_VERSION)
    parser.add_argument("--download-bds", action="store_true",
                        help="download the official Windows BDS zip if missing")
    parser.add_argument("--start-bds", action="store_true",
                        help="start BDS, query its pong, print advertiseData, stop")
    parser.add_argument("--dry-run", action="store_true",
                        help="validate inputs and print advertiseData only")
    parser.add_argument("--serial-port",
                        help="ESP32-S3 serial port (e.g. COM5); enables hosting")
    parser.add_argument("--channel", type=int, default=6, choices=(1, 6, 11),
                        help="2.4GHz Wi-Fi channel for the LDN AP (default: 6)")
    return parser


def _advertise(args, nsa_id: int, info: ServerInfo | None) -> bytes:
    version = info.version if info else "1.26.62"
    protocol = info.protocol if info else 2225
    guid = info.guid if info else "0"
    return build_advertise_data(AdvertiseParams(
        host_nsa_id=nsa_id,
        host_name=args.host_name,
        world_name=args.world_name,
        game_version=version,
        raknet_guid=guid,
        port=args.port,
        protocol_version=protocol,
    ))


def _check_prerequisites(args, lang="ja") -> int:
    """Validate NSA ID / prod.keys / world folder. Returns NSA ID."""
    try:
        nsa_id = parse_nsa_id(args.nsa_id)
    except ValueError:
        raise CliError(_msg(lang, "err_nsa")) from None
    if not args.prod_keys.is_file():
        raise CliError(_msg(lang, "err_prod_keys",
                            path=args.prod_keys))
    if args.world_dir is not None and not args.world_dir.is_dir():
        raise CliError(_msg(lang, "err_world",
                            path=args.world_dir))
    return nsa_id


def run_host(args, deps: HostDeps | None = None) -> int:
    """Full hosting flow. Returns process exit code."""
    deps = deps or HostDeps()
    out = deps.print_fn
    lang = deps.lang
    nsa_id = _check_prerequisites(args, lang)
    if args.world_dir is None:
        raise CliError(_msg(lang, "err_world_required"))
    if not args.serial_port:
        raise CliError(_msg(lang, "err_serial_required"))

    # Secrets first: fail fast on missing prod.keys fields / ldn package
    # before downloading or starting anything.
    try:
        secrets_obj = deps.assemble_secrets(args.prod_keys)
    except SecretsError as exc:
        raise CliError(str(exc)) from None

    server = None
    link = None
    session = None
    relay = None
    try:
        out(_msg(lang, "step_bds"))
        deps.ensure_bds(args.server_dir, version=args.bds_version)
        deps.configure_bds(args.server_dir, args.world_dir,
                           world_name=args.world_name, port=args.port)
        server = deps.server_factory(args.server_dir)
        server.start()
        _pump_bds_logs(server, out)
        try:
            info = deps.query_info(port=args.port,
                                   fallback_name=args.world_name)
        except TimeoutError:
            raise CliError(_msg(
                lang, "err_bds_no_response",
                port=args.port)) from None
        out(f"      BDS ready: version={info.version} "
            f"protocol={info.protocol}")
        advertise = _advertise(args, nsa_id, info)

        out(_msg(lang, "step_esp32", port=args.serial_port))
        try:
            transport = deps.transport_factory(args.serial_port)
        except ImportError:
            raise CliError(
                _msg(lang, "err_pyserial")) from None
        except Exception as exc:
            raise CliError(_msg(
                lang, "err_serial_open",
                port=args.serial_port, exc=exc)) from None
        link = deps.link_factory(
            transport, on_log=lambda text: out(f"      [ESP32] {text}"))

        def on_joined(peer_ip: str, mac: bytes, name: str) -> None:
            out(_msg(lang, "joined",
                     name=name or "(no name)",
                     mac=format_mac(mac), ip=peer_ip))

        def on_left(mac: bytes) -> None:
            out(_msg(lang, "left", mac=format_mac(mac)))

        out(_msg(lang, "step_session"))
        session = deps.session_factory(
            link, secrets_obj, advertise,
            channel=args.channel,
            host_name=args.host_name.encode("utf-8")[:31],
            on_station_authenticated=on_joined,
            on_station_left=on_left,
        )
        session.attach()
        try:
            session.start()
        except TimeoutError:
            raise CliError(
                _msg(lang, "err_esp32_no_response")) from None

        out(_msg(lang, "step_relay"))
        status = link.udp_bind(args.port)
        if status != 0:
            raise CliError(_msg(lang, "err_udp_bind", status=status))
        relay = deps.relay_factory(link, bds_port=args.port)
        relay.start()

        out(_msg(lang, "step_hosting"))
        out(_msg(lang, "stop_hint"))
        while True:
            deps.wait()
    except KeyboardInterrupt:
        out(_msg(lang, "stopping"))
        return 0
    finally:
        _cleanup(session, link, relay, server)


def _cleanup(session, link, relay, server) -> None:
    if relay is not None:
        try:
            relay.stop(close_link=False)
        except TypeError:
            relay.stop()
        except Exception:
            pass
    if session is not None and link is not None:
        for mac in list(getattr(session, "authed_macs", ())):
            try:
                link.deauth(mac)
            except Exception:
                pass
    if session is not None:
        try:
            session.stop()
        except Exception:
            pass
    if link is not None:
        try:
            link.udp_stop()
        except Exception:
            pass
        try:
            link.close()
        except Exception:
            pass
    if server is not None:
        try:
            server.stop()
        except Exception:
            pass


def _pump_bds_logs(server, out) -> None:
    proc = getattr(server, "_process", None)
    stream = getattr(proc, "stdout", None)
    if stream is None:
        return

    def pump() -> None:
        try:
            for line in stream:
                out(f"      [BDS] {line.rstrip()}")
        except Exception:
            pass

    threading.Thread(target=pump, name="bds-logs", daemon=True).start()


def main(argv: list[str] | None = None,
         deps: HostDeps | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    deps = deps or HostDeps()
    try:
        if args.serial_port and not args.dry_run and not args.start_bds:
            return run_host(args, deps)
        nsa_id = _check_prerequisites(args)
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    server: BedrockServer | None = None
    try:
        if args.download_bds:
            deps.ensure_bds(args.server_dir, version=args.bds_version)
        if args.world_dir is not None:
            deps.configure_bds(
                args.server_dir, args.world_dir,
                world_name=args.world_name, port=args.port)
        info = None
        if args.start_bds:
            server = deps.server_factory(args.server_dir)
            server.start()
            info = deps.query_info(port=args.port,
                                   fallback_name=args.world_name)
            print(f"BDS ready: version={info.version} "
                  f"protocol={info.protocol} guid={info.guid}")
        advertise = _advertise(args, nsa_id, info)
        print(f"advertiseData: {len(advertise)} bytes")
        print(advertise.hex())
        if not args.start_bds and not args.dry_run:
            print("note: hosting needs --serial-port (see README).")
        return 0
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        if server is not None:
            server.stop()


if __name__ == "__main__":
    raise SystemExit(main())
