"""Regras das salas. Nada aqui sabe que MCP existe."""

import json
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

DADOS = Path(__file__).resolve().parent.parent / "dados"
SAO_PAULO = timezone(timedelta(hours=-3))
ABERTURA, FECHAMENTO = time(8), time(20)
DURACAO_MAXIMA = timedelta(hours=2)
MAXIMO_DE_ALTERNATIVAS = 3


class ErroDeRegra(Exception):
    """Pedido recusado por uma regra de negocio. A mensagem vai para o cliente."""


@dataclass
class Reserva:
    id: str
    sala: str
    inicio: str
    fim: str
    responsavel: str


def ler_data(texto: str) -> datetime:
    try:
        # O Python 3.10 ainda nao entende o sufixo "Z".
        data = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    except ValueError:
        raise ErroDeRegra(f"Data invalida: {texto}") from None
    return data.replace(tzinfo=SAO_PAULO) if data.tzinfo is None else data.astimezone(SAO_PAULO)


class CentralDeSalas:
    def __init__(self) -> None:
        self.salas: list[dict] = json.loads((DADOS / "salas.json").read_text(encoding="utf-8"))
        self.reservas = [Reserva(**r) for r in json.loads((DADOS / "reservas.json").read_text(encoding="utf-8"))]
        self.politica = (DADOS / "politica-de-uso.md").read_text(encoding="utf-8")
        self.versao_politica = self.politica.splitlines()[0].removeprefix("versao:").strip()

    def validar(self, sala: str, inicio: str, fim: str) -> None:
        if all(s["id"] != sala for s in self.salas):
            raise ErroDeRegra(f"Sala inexistente: {sala}")
        i, f = ler_data(inicio), ler_data(fim)
        if f <= i:
            raise ErroDeRegra("Intervalo invalido: fim deve ser posterior a inicio")
        abre = datetime.combine(i.date(), ABERTURA, SAO_PAULO)
        fecha = datetime.combine(i.date(), FECHAMENTO, SAO_PAULO)
        if i < abre or f > fecha:
            raise ErroDeRegra("Fora da janela de uso: a politica permite reservas entre 08:00 e 20:00")
        if f - i > DURACAO_MAXIMA:
            raise ErroDeRegra("Duracao acima do limite: a politica permite no maximo 2 horas")

    def conflitos(self, sala: str, inicio: str, fim: str) -> list[Reserva]:
        i, f = ler_data(inicio), ler_data(fim)
        # Encostar nao e sobrepor: 14h-15h e 15h-16h convivem.
        return [r for r in self.reservas if r.sala == sala and ler_data(r.inicio) < f and i < ler_data(r.fim)]

    def alternativas(self, sala: str, inicio: str, fim: str) -> list[str]:
        minima = next(s["capacidade"] for s in self.salas if s["id"] == sala)
        candidatas = [
            s for s in self.salas
            if s["id"] != sala and s["capacidade"] >= minima and not self.conflitos(s["id"], inicio, fim)
        ]
        candidatas.sort(key=lambda s: (s["capacidade"], s["id"]))
        return [s["id"] for s in candidatas[:MAXIMO_DE_ALTERNATIVAS]]

    def reservar(self, sala: str, inicio: str, fim: str, responsavel: str) -> Reserva:
        reserva = Reserva(f"res-{len(self.reservas) + 1:04d}", sala, inicio, fim, responsavel)
        self.reservas.append(reserva)
        return reserva
