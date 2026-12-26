"""Registra no stderr cada request MCP: metodo, id e traceparent.

Fica na camada HTTP, por fora do SDK, para registrar tambem o que o SDK recusa
antes de chegar em qualquer tool (sem _meta, requestState adulterado etc.).
"""

import json
import sys


class RegistroDeRequests:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)

        corpo = bytearray()

        async def receber():
            mensagem = await receive()
            if mensagem["type"] == "http.request":
                corpo.extend(mensagem.get("body", b""))
                if not mensagem.get("more_body"):
                    registrar(bytes(corpo))
            return mensagem

        await self.app(scope, receber, send)


def registrar(corpo: bytes) -> None:
    try:
        mensagem = json.loads(corpo)
        params = mensagem.get("params") or {}
        meta = params.get("_meta") or {}
        campos = {"metodo": mensagem.get("method"), "id": mensagem.get("id"), "traceparent": meta.get("traceparent")}
        alvo = params.get("name") or params.get("uri")
        if alvo:
            campos["alvo"] = alvo
        if "requestState" in params:
            campos["retry"] = True  # so o fato: o valor do requestState nao vai para o log
    except (ValueError, AttributeError):
        campos = {"metodo": None, "id": None, "traceparent": None, "erro": "corpo ilegivel"}
    # JSON escapa quebras de linha, entao o cliente nao consegue forjar linhas de log.
    print("[mcp]", json.dumps(campos), file=sys.stderr, flush=True)
