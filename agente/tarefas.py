"""A Task do A2A: identidade, estado e produto."""

import json
import uuid
from dataclasses import dataclass, field

from cliente_mcp import Pausa

SUBMITTED = "TASK_STATE_SUBMITTED"
WORKING = "TASK_STATE_WORKING"
INPUT_REQUIRED = "TASK_STATE_INPUT_REQUIRED"
COMPLETED = "TASK_STATE_COMPLETED"
CANCELED = "TASK_STATE_CANCELED"
FAILED = "TASK_STATE_FAILED"

# Os terminais nao aparecem como origem: deles nao se sai.
TRANSICOES = {
    SUBMITTED: {WORKING},
    WORKING: {INPUT_REQUIRED, COMPLETED, CANCELED, FAILED},
    INPUT_REQUIRED: {INPUT_REQUIRED, WORKING},
}


def novo_id(prefixo: str) -> str:
    return f"{prefixo}-{uuid.uuid4().hex}"


@dataclass
class Tarefa:
    trace: str
    id: str = field(default_factory=lambda: novo_id("task"))
    context_id: str = field(default_factory=lambda: novo_id("ctx"))
    estado: str = SUBMITTED
    mensagem: dict | None = None
    historico: list[dict] = field(default_factory=list)
    artifacts: list[dict] = field(default_factory=list)

    # Memoria interna do agente. `publica()` nao inclui nada daqui.
    tool: str = ""
    argumentos: dict = field(default_factory=dict)
    politica: str = ""
    pausa: Pausa | None = None

    def receber(self, mensagem: dict) -> None:
        self.historico.append({**mensagem, "taskId": self.id, "contextId": self.context_id})

    def mudar(self, estado: str, texto: str | None = None) -> None:
        if estado not in TRANSICOES.get(self.estado, set()):
            raise RuntimeError(f"transicao invalida: {self.estado} -> {estado}")
        self.estado = estado
        self.mensagem = None
        if texto is not None:
            self.mensagem = {
                "messageId": novo_id("msg"),
                "role": "ROLE_AGENT",
                "parts": [{"text": texto}],
                "taskId": self.id,
                "contextId": self.context_id,
            }
            self.historico.append(self.mensagem)

    def anexar(self, nome: str, conteudo: dict) -> None:
        texto = json.dumps(conteudo, ensure_ascii=False)
        self.artifacts.append({"artifactId": novo_id("art"), "name": nome, "parts": [{"text": texto}]})

    def publica(self) -> dict:
        status = {"state": self.estado}
        if self.mensagem:
            status["message"] = self.mensagem
        return {
            "id": self.id,
            "contextId": self.context_id,
            "status": status,
            "history": self.historico,
            "artifacts": self.artifacts,
        }
