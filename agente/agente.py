"""O agente como servidor A2A v1.0 (JSON-RPC sobre HTTP, porta 7300)."""

import json
import logging
import os
from contextlib import asynccontextmanager

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

import ponte
from cliente_mcp import ClienteDeSalas, novo_traceparent
from tarefas import INPUT_REQUIRED, Tarefa

PORTA = int(os.environ.get("AGENTE_PORT", "7300"))
URL_PUBLICA = os.environ.get("AGENTE_URL", f"http://localhost:{PORTA}").rstrip("/")
URL_MCP = os.environ.get("MCP_URL", "http://localhost:7301/mcp")

CARD = {
    "name": "Central de Salas",
    "description": "Reserva salas de reuniao da Hill Valley Tech.",
    "provider": {"organization": "Hill Valley Tech", "url": "https://hillvalley.example"},
    "version": "1.0.0",
    "supportedInterfaces": [{"url": f"{URL_PUBLICA}/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}],
    "capabilities": {"streaming": False, "pushNotifications": False, "extendedAgentCard": False},
    "defaultInputModes": ["text/plain"],
    "defaultOutputModes": ["text/plain"],
    "skills": [
        {
            "id": "reservar-sala",
            "name": "Reservar sala",
            "description": "Reserva uma sala em um intervalo. Se houver conflito, pergunta qual alternativa usar.",
            "tags": ["salas", "agenda"],
            "inputModes": ["text/plain"],
            "outputModes": ["text/plain"],
            "examples": [
                "reservar sala=sala-garagem inicio=2026-11-03T14:00:00-03:00 "
                "fim=2026-11-03T15:00:00-03:00 responsavel=Marty"
            ],
        }
    ],
}

JSON_INVALIDO, REQUEST_INVALIDO, METODO_INEXISTENTE, PARAMS_INVALIDOS = -32700, -32600, -32601, -32602
TASK_NAO_ENCONTRADA, OPERACAO_NAO_SUPORTADA = -32001, -32004  # codigos do A2A

tarefas: dict[str, Tarefa] = {}


class ErroA2A(Exception):
    def __init__(self, codigo: int, mensagem: str) -> None:
        super().__init__(mensagem)
        self.codigo = codigo


def buscar(task_id) -> Tarefa:
    tarefa = tarefas.get(task_id) if isinstance(task_id, str) else None
    if tarefa is None:
        raise ErroA2A(TASK_NAO_ENCONTRADA, "Task nao encontrada")
    return tarefa


async def send_message(params: dict, traceparent: str | None, mcp: ClienteDeSalas) -> Tarefa:
    mensagem = params.get("message")
    partes = mensagem.get("parts") if isinstance(mensagem, dict) else None
    if not isinstance(partes, list) or not partes:
        raise ErroA2A(PARAMS_INVALIDOS, "message.parts e obrigatorio")
    texto = " ".join(p["text"] for p in partes if isinstance(p, dict) and isinstance(p.get("text"), str))

    if not mensagem.get("taskId"):
        tarefa = Tarefa(trace=novo_traceparent(traceparent))
        tarefas[tarefa.id] = tarefa
        tarefa.receber(mensagem)
        await ponte.iniciar(tarefa, texto, mcp)
        return tarefa

    tarefa = buscar(mensagem["taskId"])
    if mensagem.get("contextId") not in (None, "", tarefa.context_id):
        raise ErroA2A(PARAMS_INVALIDOS, "contextId nao corresponde a Task")
    if tarefa.estado != INPUT_REQUIRED:
        raise ErroA2A(OPERACAO_NAO_SUPORTADA, f"A Task esta em {tarefa.estado} e nao aceita mensagens")
    if traceparent:
        tarefa.trace = novo_traceparent(traceparent)
    tarefa.receber(mensagem)
    await ponte.continuar(tarefa, texto, mcp)
    return tarefa


async def a2a(request: Request) -> JSONResponse:
    id_do_request = None
    try:
        try:
            corpo = json.loads(await request.body())
        except ValueError:
            raise ErroA2A(JSON_INVALIDO, "JSON invalido") from None
        if not isinstance(corpo, dict) or corpo.get("jsonrpc") != "2.0":
            raise ErroA2A(REQUEST_INVALIDO, "Request JSON-RPC 2.0 invalido")
        id_do_request = corpo.get("id")
        params = corpo.get("params")
        if not isinstance(params, dict):
            raise ErroA2A(PARAMS_INVALIDOS, "params deve ser um objeto")

        if corpo.get("method") == "SendMessage":
            tarefa = await send_message(params, request.headers.get("traceparent"), request.app.state.mcp)
        elif corpo.get("method") == "GetTask":
            tarefa = buscar(params.get("id"))
        else:
            raise ErroA2A(METODO_INEXISTENTE, "Metodo nao encontrado")
    except ErroA2A as erro:
        return JSONResponse(
            {"jsonrpc": "2.0", "id": id_do_request, "error": {"code": erro.codigo, "message": str(erro)}}
        )
    return JSONResponse({"jsonrpc": "2.0", "id": id_do_request, "result": {"task": tarefa.publica()}})


async def agent_card(_: Request) -> JSONResponse:
    return JSONResponse(CARD)


@asynccontextmanager
async def ciclo_de_vida(app: Starlette):
    async with ClienteDeSalas.conectar(URL_MCP) as mcp:
        app.state.mcp = mcp
        yield


app = Starlette(
    routes=[
        Route("/.well-known/agent-card.json", agent_card),
        Route("/a2a", a2a, methods=["POST"]),
    ],
    lifespan=ciclo_de_vida,
)

if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    uvicorn.run(app, host="localhost", port=PORTA)
