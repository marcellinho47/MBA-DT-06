"""A ponte: traduz o input_required do MCP em pausa da Task, e a resposta em retry."""

import logging
import re

from mcp.shared.exceptions import MCPError
from mcp.types import ElicitResult

from cliente_mcp import ClienteDeSalas, ErroDaTool, Pausa
from tarefas import CANCELED, COMPLETED, FAILED, INPUT_REQUIRED, WORKING, Tarefa

TOOL_DE_RESERVA = "reservar_sala"
FORMATO = "reservar sala=<id> inicio=<iso8601> fim=<iso8601> responsavel=<nome>"
PEDIDO = re.compile(r"reservar sala=(?P<sala>\S+) inicio=(?P<inicio>\S+) fim=(?P<fim>\S+) responsavel=(?P<responsavel>.+)")
CAMPOS_DO_ARTIFACT = ("reserva", "sala", "inicio", "fim", "responsavel")

log = logging.getLogger("agente")


async def iniciar(tarefa: Tarefa, texto: str, mcp: ClienteDeSalas) -> None:
    tarefa.mudar(WORKING)
    pedido = PEDIDO.fullmatch(texto.strip())
    if not pedido:
        return tarefa.mudar(FAILED, f"Pedido invalido. Formato esperado: {FORMATO}")
    try:
        tools = await mcp.descobrir(tarefa.trace)
        if TOOL_DE_RESERVA not in tools:
            return tarefa.mudar(FAILED, "O servidor de salas nao oferece reserva")
        tarefa.politica = await mcp.versao_da_politica(tarefa.trace)
    except Exception:
        return _falhar(tarefa)
    tarefa.tool = TOOL_DE_RESERVA
    tarefa.argumentos = pedido.groupdict()
    await _chamar(tarefa, mcp)


async def continuar(tarefa: Tarefa, texto: str, mcp: ClienteDeSalas) -> None:
    pausa = tarefa.pausa
    escolha = texto.strip().removeprefix("escolha=") if texto.strip().startswith("escolha=") else None
    if escolha == "recusar":
        resposta = ElicitResult(action="decline")
    elif escolha in pausa.opcoes:
        resposta = ElicitResult(action="accept", content={pausa.campo: escolha})
    else:
        return _pausar(tarefa, pausa)

    # Sair de INPUT_REQUIRED antes do await impede que uma segunda resposta
    # simultanea reaproveite a mesma pausa.
    tarefa.mudar(WORKING)
    tarefa.pausa = None
    await _chamar(tarefa, mcp, pausa, resposta)


async def _chamar(
    tarefa: Tarefa, mcp: ClienteDeSalas, pausa: Pausa | None = None, resposta: ElicitResult | None = None
) -> None:
    try:
        # No retry, o requestState guardado na Task volta intacto para o servidor MCP.
        resultado = await mcp.chamar(tarefa.tool, tarefa.argumentos, tarefa.trace, pausa, resposta)
    except ErroDaTool as erro:
        return tarefa.mudar(FAILED, str(erro))
    except MCPError as erro:
        log.warning("Task %s: erro MCP %s: %s", tarefa.id, erro.error.code, erro.error.message)
        return tarefa.mudar(FAILED, f"O servidor de salas recusou o pedido: {erro.error.message}")
    except Exception:
        return _falhar(tarefa)

    if isinstance(resultado, Pausa):
        return _pausar(tarefa, resultado)
    if not resultado.get("reservado"):
        return tarefa.mudar(CANCELED, "Reserva cancelada: alternativas recusadas.")
    artifact = {campo: resultado[campo] for campo in CAMPOS_DO_ARTIFACT}
    tarefa.anexar("reserva", {**artifact, "politica": tarefa.politica})
    tarefa.mudar(COMPLETED, f"Reserva {resultado['reserva']} confirmada na {resultado['sala']}.")


def _pausar(tarefa: Tarefa, pausa: Pausa) -> None:
    """input_required do MCP -> TASK_STATE_INPUT_REQUIRED do A2A."""
    tarefa.pausa = pausa
    tarefa.mudar(INPUT_REQUIRED, "alternativas: " + ", ".join(pausa.opcoes))


def _falhar(tarefa: Tarefa) -> None:
    log.exception("Task %s falhou", tarefa.id)
    tarefa.mudar(FAILED, "Nao foi possivel falar com o servidor de salas.")
