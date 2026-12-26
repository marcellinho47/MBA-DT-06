"""O agente como host MCP: fala com o servidor de salas por HTTP."""

import re
import secrets
from contextlib import asynccontextmanager
from dataclasses import dataclass

from mcp import Client
from mcp.types import (
    CallToolResult,
    ElicitationCapability,
    ElicitResult,
    FormElicitationCapability,
    Implementation,
    InputRequiredResult,
    Tool,
)

VERSAO_MCP = "2026-07-28"
TRACEPARENT = re.compile(r"[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-([0-9a-f]{2})")


@dataclass
class Pausa:
    """O input_required do MCP, traduzido para o que a Task precisa guardar."""

    chave: str  # nome da pergunta, escolhido pelo servidor
    campo: str  # nome do campo que a resposta preenche
    opcoes: list[str]
    request_state: str | None  # opaco: guardar e ecoar, nunca abrir


class ErroDaTool(Exception):
    """A tool respondeu isError: true."""


def novo_traceparent(recebido: str | None) -> str:
    """Mantem o trace-id de quem chamou e gera um span-id novo."""
    achado = TRACEPARENT.fullmatch(recebido or "")
    trace_id, flags = achado.groups() if achado else (secrets.token_hex(16), "01")
    return f"00-{trace_id}-{secrets.token_hex(8)}-{flags}"


async def _nunca_responder(*_):
    # Registrar um callback e o que faz o SDK declarar a capability de elicitation.
    # Ele nunca roda, porque `allow_input_required=True` nos entrega a pergunta crua.
    raise RuntimeError("a elicitation deve ser respondida pelo cliente A2A")


class ClienteDeSalas:
    def __init__(self, cliente: Client) -> None:
        self._cliente = cliente

    @classmethod
    @asynccontextmanager
    async def conectar(cls, url: str):
        # Um unico cliente para o processo inteiro: o contador de ids do JSON-RPC vive
        # nele, e e isso que garante um id novo em cada retry. Nao ha sessao: todo
        # request leva versao e capabilities no _meta. Fixar `mode` dispensa a
        # negociacao inicial, entao o agente sobe mesmo sem o servidor MCP no ar.
        async with Client(
            url,
            mode=VERSAO_MCP,
            client_info=Implementation(name="agente-central-de-salas", version="1.0.0"),
            elicitation_callback=_nunca_responder,
            elicitation_capabilities=ElicitationCapability(form=FormElicitationCapability()),
            keep_open_on_network_error=True,
            read_timeout_seconds=15,
            cache=None,
        ) as cliente:
            yield cls(cliente)

    async def descobrir(self, trace: str) -> dict[str, Tool]:
        resultado = await self._cliente.list_tools(meta={"traceparent": novo_traceparent(trace)})
        return {tool.name: tool for tool in resultado.tools}

    async def versao_da_politica(self, trace: str) -> str:
        resultado = await self._cliente.read_resource("politica://uso", meta={"traceparent": novo_traceparent(trace)})
        return resultado.contents[0].text.splitlines()[0].removeprefix("versao:").strip()

    async def chamar(
        self, tool: str, argumentos: dict, trace: str, pausa: Pausa | None = None, resposta: ElicitResult | None = None
    ) -> dict | Pausa:
        """Chama a tool. Com `pausa` e `resposta`, e o retry do pedido original."""
        retry = {}
        if pausa and resposta:
            retry = {"input_responses": {pausa.chave: resposta}, "request_state": pausa.request_state}
        resultado = await self._cliente.session.call_tool(
            tool,
            argumentos,
            meta={"traceparent": novo_traceparent(trace)},
            allow_input_required=True,
            **retry,
        )
        if isinstance(resultado, InputRequiredResult):
            return _ler_pausa(resultado)
        if resultado.is_error:
            raise ErroDaTool(_texto(resultado))
        return resultado.structured_content or {}


def _ler_pausa(resultado: InputRequiredResult) -> Pausa:
    # Uma pergunta, com um campo: os nomes vem do servidor, nao deste codigo.
    ((chave, pedido),) = (resultado.input_requests or {}).items()
    ((campo, schema),) = pedido.params.requested_schema["properties"].items()
    opcoes = schema.get("enum") or [schema["const"]]
    return Pausa(chave, campo, opcoes, resultado.request_state)


def _texto(resultado: CallToolResult) -> str:
    return "\n".join(bloco.text for bloco in resultado.content if bloco.type == "text")
