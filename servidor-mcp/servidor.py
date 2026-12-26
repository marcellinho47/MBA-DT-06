"""Servidor MCP da central de salas (Streamable HTTP, porta 7301)."""

import os
import sys

import uvicorn
from mcp.server.mcpserver import Context, MCPServer, RequestStateSecurity
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from mcp.types import (
    MISSING_REQUIRED_CLIENT_CAPABILITY,
    ElicitRequest,
    ElicitRequestFormParams,
    ElicitResult,
    InputRequiredResult,
)
from pydantic import BaseModel

from dominio import CentralDeSalas, ErroDeRegra
from registro import RegistroDeRequests

PORTA = int(os.environ.get("MCP_PORT", "7301"))
VALIDADE_DO_ESTADO = 15 * 60  # segundos
CHAVE_DA_PERGUNTA = "escolha_de_sala"

segredo = os.environ.get("REQUEST_STATE_SECRET", "")
if len(segredo.encode()) < 32:
    sys.exit(
        "Defina REQUEST_STATE_SECRET com pelo menos 32 bytes aleatorios. Gere com:\n"
        '  python -c "import secrets; print(secrets.token_hex(32))"'
    )

central = CentralDeSalas()

# O SDK cifra e autentica (AES-256-GCM) todo requestState que sai, e verifica todo
# requestState que volta: adulterado, expirado ou com argumentos trocados vira -32602
# antes de chegar na tool.
mcp = MCPServer(
    "central-de-salas",
    version="1.0.0",
    request_state_security=RequestStateSecurity(keys=[segredo], ttl=VALIDADE_DO_ESTADO),
)


class Sala(BaseModel):
    id: str
    nome: str
    capacidade: int
    recursos: list[str]


class Salas(BaseModel):
    salas: list[Sala]


class ReservaEmConflito(BaseModel):
    id: str
    sala: str
    inicio: str
    fim: str
    responsavel: str


class Disponibilidade(BaseModel):
    sala: str
    inicio: str
    fim: str
    livre: bool
    conflitos: list[ReservaEmConflito]


class ResultadoDaReserva(BaseModel):
    reservado: bool
    reserva: str | None = None
    sala: str | None = None
    inicio: str | None = None
    fim: str | None = None
    responsavel: str | None = None
    politica: str | None = None
    motivo: str | None = None


class Pedido(BaseModel):
    """O que viaja dentro do requestState: tudo que e preciso para retomar."""

    sala: str
    inicio: str
    fim: str
    responsavel: str
    alternativas: list[str] = []


def validar(sala: str, inicio: str, fim: str) -> None:
    try:
        central.validar(sala, inicio, fim)
    except ErroDeRegra as erro:
        # ToolError vira um resultado com isError: true, e nao um erro de protocolo.
        raise ToolError(str(erro)) from None


@mcp.tool()
async def listar_salas() -> Salas:
    """Lista todas as salas com capacidade e recursos."""
    return Salas(salas=[Sala(**s) for s in central.salas])


@mcp.tool()
async def consultar_disponibilidade(sala: str, inicio: str, fim: str) -> Disponibilidade:
    """Diz se uma sala esta livre no intervalo, e quais reservas conflitam."""
    validar(sala, inicio, fim)
    conflitos = [ReservaEmConflito(**vars(r)) for r in central.conflitos(sala, inicio, fim)]
    return Disponibilidade(sala=sala, inicio=inicio, fim=fim, livre=not conflitos, conflitos=conflitos)


@mcp.tool()
async def reservar_sala(
    sala: str, inicio: str, fim: str, responsavel: str, ctx: Context
) -> ResultadoDaReserva | InputRequiredResult:
    """Reserva uma sala. Se o intervalo estiver ocupado, pergunta qual alternativa usar."""
    if ctx.request_state is not None:
        # Retry. A partir daqui valem os dados selados, nunca os argumentos reenviados.
        return retomar(Pedido.model_validate_json(ctx.request_state), ctx)

    validar(sala, inicio, fim)
    pedido = Pedido(sala=sala, inicio=inicio, fim=fim, responsavel=responsavel)
    if central.conflitos(sala, inicio, fim):
        return pedir_escolha(pedido, ctx)
    return concluir(pedido, sala)


def retomar(pedido: Pedido, ctx: Context) -> ResultadoDaReserva | InputRequiredResult:
    resposta = (ctx.input_responses or {}).get(CHAVE_DA_PERGUNTA)
    if not isinstance(resposta, ElicitResult):
        return pedir_escolha(pedido, ctx)
    if resposta.action != "accept":
        return ResultadoDaReserva(reservado=False, motivo="recusado" if resposta.action == "decline" else "cancelado")

    escolhida = (resposta.content or {}).get("sala")
    # A alternativa pode ter sido ocupada enquanto o usuario pensava: pergunta de novo.
    if escolhida not in pedido.alternativas or central.conflitos(escolhida, pedido.inicio, pedido.fim):
        return pedir_escolha(pedido, ctx)
    return concluir(pedido, escolhida)


def concluir(pedido: Pedido, sala: str) -> ResultadoDaReserva:
    r = central.reservar(sala, pedido.inicio, pedido.fim, pedido.responsavel)
    return ResultadoDaReserva(
        reservado=True, reserva=r.id, sala=r.sala, inicio=r.inicio, fim=r.fim,
        responsavel=r.responsavel, politica=central.versao_politica,
    )


def pedir_escolha(pedido: Pedido, ctx: Context) -> InputRequiredResult:
    """Encerra a resposta com uma pergunta. Nada fica guardado neste processo."""
    alternativas = central.alternativas(pedido.sala, pedido.inicio, pedido.fim)
    if not alternativas:
        raise ToolError("Sem alternativas disponiveis no intervalo")
    exigir_elicitation_em_form(ctx)
    pergunta = ElicitRequest(
        params=ElicitRequestFormParams(
            message="A sala pedida esta ocupada nesse intervalo. Escolha uma alternativa.",
            requested_schema={
                "type": "object",
                "properties": {"sala": {"type": "string", "enum": alternativas}},
                "required": ["sala"],
            },
        )
    )
    estado = pedido.model_copy(update={"alternativas": alternativas})
    return InputRequiredResult(
        input_requests={CHAVE_DA_PERGUNTA: pergunta},
        request_state=estado.model_dump_json(),  # sai daqui em claro; o SDK sela na borda
    )


def exigir_elicitation_em_form(ctx: Context) -> None:
    capacidades = ctx.client_capabilities
    elicitation = capacidades.elicitation if capacidades else None
    # Pela spec, `elicitation: {}` vazio equivale a form mode.
    if elicitation is None or (elicitation.form is None and elicitation.url is not None):
        raise MCPError(
            code=MISSING_REQUIRED_CLIENT_CAPABILITY,
            message="O cliente nao declarou a capability de elicitation em form mode",
            data={"requiredCapabilities": {"elicitation": {"form": {}}}},
        )


@mcp.resource("politica://uso", mime_type="text/markdown")
def politica_de_uso() -> str:
    """Politica de uso das salas. A primeira linha declara a versao."""
    return central.politica


if __name__ == "__main__":
    app = mcp.streamable_http_app(json_response=True, stateless_http=True, host="localhost")
    # "localhost" atende em IPv4 e IPv6.
    uvicorn.run(RegistroDeRequests(app), host="localhost", port=PORTA, access_log=False)
