#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Monitor de gestos - ESP32-S3 (2x HC-SR04 + rede neural)

Le a porta serial e mostra em tempo real:
  D,tempo_ms,d1,d2          -> leituras dos sensores (a cada ~70 ms)
  G,gesto,movimento,margem  -> resultado da classificacao (a cada janela de 3 s)

Tambem aceita o formato do firmware de COLETA (sem prefixo):
  tempo_ms,d1,d2
Nesse caso so ha leituras (nenhuma classificacao) e a janela de 3 s e
fechada pelo proprio monitor, pelo relogio do ESP32.

Tempo: o que aparece nos graficos e sempre relativo ao inicio da janela
(a 1a leitura da janela e o tempo 0), calculado aqui a partir do relogio
do ESP32. Funciona tanto se o firmware manda millis() absoluto quanto se
ja manda o tempo relativo.

Instalacao:
  pip install pyserial matplotlib

Uso:
  python monitor_gestos.py                     # usa a porta fixa COM4
  python monitor_gestos.py --porta COM5        # usa outra porta, se precisar
  python monitor_gestos.py --listar            # lista as portas seriais
  python monitor_gestos.py --demo              # dados simulados (sem hardware)

Atencao: so um programa abre a porta serial por vez. Feche o script de
coleta e o monitor serial da IDE antes de abrir este.
"""

import argparse
import random
import sys
import threading
import time
from collections import deque

import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation
from matplotlib.gridspec import GridSpec

# ---- Mesmos valores do firmware -------------------------------------------
JANELA_MS = 3000
PERIODO_MS = 70
DIST_MIN_CM = 2.0
DIST_MAX_CM = 20.0

# ---- Porta serial ---------------------------------------------------------
PORTA_PADRAO = "COM4"

# ---- Configuracoes da interface -------------------------------------------
HISTORICO_MAX = 10
INTERVALO_ATUALIZACAO_MS = 50

COR_D1 = "#4cc9f0"
COR_D2 = "#f72585"
COR_OK = "#06d6a0"
COR_NEUTRA = "#9aa0a6"

NAN = float("nan")


# =============================================================================
# ESTADO COMPARTILHADO ENTRE A THREAD DE LEITURA E A INTERFACE
# =============================================================================

class Estado:
    def __init__(self):
        self.lock = threading.Lock()

        # Janela em andamento (tempos relativos ao inicio da janela)
        self.t, self.d1, self.d2 = [], [], []
        self.t0 = None            # relogio do ESP32 na 1a leitura da janela
        self.t_esp_ultimo = None  # ultimo carimbo recebido (detecta reinicio)

        # Ultima janela concluida (congelada na tela)
        self.ult_t, self.ult_d1, self.ult_d2 = [], [], []

        # Ultimo resultado
        self.gesto = None
        self.movimento = None
        self.margem = None
        self.total_janelas = 0
        self.historico = deque(maxlen=HISTORICO_MAX)

        # Diagnostico da serial
        self.linhas_ok = 0
        self.linhas_ignoradas = 0
        self.ultima_ignorada = ""
        self.modo_coleta = False  # chegaram linhas sem o prefixo "D,"

        self.status = "Iniciando..."

    def _limpar_janela_atual(self):
        self.t, self.d1, self.d2 = [], [], []
        self.t0 = None

    def novo_dado(self, t, d1, d2, formato_coleta=False):
        # O firmware devolve -1 quando a leitura e invalida / fora de faixa
        d1 = NAN if d1 < 0 else d1
        d2 = NAN if d2 < 0 else d2

        with self.lock:
            if formato_coleta:
                self.modo_coleta = True

            # Tempo voltou para tras: o ESP32 reiniciou ou uma nova janela comecou
            if self.t_esp_ultimo is not None and t < self.t_esp_ultimo:
                self._limpar_janela_atual()

            self.t_esp_ultimo = t

            # O firmware de coleta nao manda "G": o monitor fecha a janela
            # sozinho quando passam JANELA_MS no relogio do ESP32.
            if (formato_coleta and self.t0 is not None
                    and t - self.t0 >= JANELA_MS):
                self.ult_t, self.ult_d1, self.ult_d2 = self.t, self.d1, self.d2
                self._limpar_janela_atual()

            # A 1a leitura da janela e o tempo 0
            if self.t0 is None:
                self.t0 = t

            self.t.append(t - self.t0)
            self.d1.append(d1)
            self.d2.append(d2)

    def novo_resultado(self, gesto, movimento, margem):
        with self.lock:
            # A janela atual terminou: congela e comeca outra
            self.ult_t, self.ult_d1, self.ult_d2 = self.t, self.d1, self.d2
            self._limpar_janela_atual()

            self.gesto = gesto
            self.movimento = movimento
            self.margem = margem
            self.total_janelas += 1
            self.historico.appendleft(
                (self.total_janelas, gesto, movimento, margem)
            )

    def contar_linha(self, reconhecida, linha=""):
        with self.lock:
            if reconhecida:
                self.linhas_ok += 1
            else:
                self.linhas_ignoradas += 1
                self.ultima_ignorada = linha

    def snapshot(self):
        with self.lock:
            return {
                "t": list(self.t),
                "d1": list(self.d1),
                "d2": list(self.d2),
                "ult_t": list(self.ult_t),
                "ult_d1": list(self.ult_d1),
                "ult_d2": list(self.ult_d2),
                "gesto": self.gesto,
                "movimento": self.movimento,
                "margem": self.margem,
                "total": self.total_janelas,
                "historico": list(self.historico),
                "status": self.status,
                "ok": self.linhas_ok,
                "ignoradas": self.linhas_ignoradas,
                "ultima_ignorada": self.ultima_ignorada,
                "modo_coleta": self.modo_coleta,
            }


# =============================================================================
# LEITURA SERIAL
# =============================================================================

def processar_linha(linha, estado):
    """
    Interpreta as linhas:
      D,tempo_ms,d1,d2          (firmware de inferencia)
      G,gesto,movimento,margem  (firmware de inferencia)
      tempo_ms,d1,d2            (firmware de coleta, sem prefixo)
    Qualquer outra coisa e contada como ignorada (aparece no rodape).
    """
    partes = linha.strip().split(",")

    try:
        if partes[0] == "D" and len(partes) == 4:
            estado.novo_dado(
                float(partes[1]), float(partes[2]), float(partes[3])
            )

        elif partes[0] == "G" and len(partes) == 4:
            estado.novo_resultado(
                partes[1], partes[2] == "1", int(partes[3])
            )

        elif len(partes) == 3:
            estado.novo_dado(
                float(partes[0]), float(partes[1]), float(partes[2]),
                formato_coleta=True,
            )

        else:
            estado.contar_linha(False, linha)
            return

    except ValueError:
        # Linha corrompida (comum logo apos abrir a porta) ou texto de boot
        estado.contar_linha(False, linha)
        return

    estado.contar_linha(True)


def thread_serial(porta, baud, estado, parar):
    import serial

    while not parar.is_set():
        try:
            with serial.Serial(porta, baud, timeout=1) as ser:
                estado.status = f"Conectado em {porta} @ {baud} baud"

                while not parar.is_set():
                    bruto = ser.readline()
                    if not bruto:
                        continue

                    linha = bruto.decode("utf-8", errors="ignore").strip()
                    if not linha:
                        continue

                    processar_linha(linha, estado)

        except (serial.SerialException, OSError) as erro:
            estado.status = f"Sem conexao ({erro}). Tentando novamente..."
            time.sleep(1)


def thread_demo(estado, parar):
    """Gera dados falsos: uma mao passando de um sensor para o outro."""
    estado.status = "MODO DEMONSTRACAO (dados simulados)"

    while not parar.is_set():
        sentido = random.choice([1, -1])
        centros = (900, 1700) if sentido == 1 else (1700, 900)
        t = 0

        while not parar.is_set():
            d = []
            for centro in centros:
                if abs(t - centro) < 350:
                    d.append(
                        8 + 4 * abs(t - centro) / 350
                        + random.uniform(-0.3, 0.3)
                    )
                else:
                    d.append(-1)

            estado.novo_dado(t, d[0], d[1])
            estado.contar_linha(True)

            if t >= JANELA_MS:
                break

            time.sleep(PERIODO_MS / 1000)
            t += PERIODO_MS

        nome = "demo_X->Y" if sentido == 1 else "demo_Y->X"
        estado.novo_resultado(nome, True, random.randint(20, 120))


# =============================================================================
# INTERFACE GRAFICA
# =============================================================================

def configurar_eixo(ax, titulo):
    ax.set_title(titulo, loc="left", fontsize=11)
    ax.set_xlim(0, JANELA_MS)
    ax.set_ylim(0, DIST_MAX_CM + 2)
    ax.set_xlabel("tempo dentro da janela (ms)")
    ax.set_ylabel("distancia (cm)")
    ax.axhspan(0, DIST_MIN_CM, color="white", alpha=0.08)
    ax.axhline(DIST_MAX_CM, color="white", alpha=0.25, linestyle="--",
               linewidth=1)
    ax.grid(alpha=0.2)


def criar_interface(estado):
    plt.style.use("dark_background")

    fig = plt.figure(figsize=(12.5, 7))
    fig.canvas.manager.set_window_title("Monitor de Gestos - ESP32-S3")

    gs = GridSpec(2, 2, figure=fig, width_ratios=[3, 1.25],
                  hspace=0.45, wspace=0.12,
                  left=0.06, right=0.98, top=0.93, bottom=0.09)

    ax_live = fig.add_subplot(gs[0, 0])
    ax_last = fig.add_subplot(gs[1, 0])
    ax_info = fig.add_subplot(gs[:, 1])
    ax_info.axis("off")

    configurar_eixo(ax_live, "Janela atual")
    configurar_eixo(ax_last, "Ultima janela concluida")

    # Linhas dos graficos
    kw = dict(marker="o", markersize=3, linewidth=1.5)
    live_d1, = ax_live.plot([], [], color=COR_D1, label="Sensor X (d1)", **kw)
    live_d2, = ax_live.plot([], [], color=COR_D2, label="Sensor Y (d2)", **kw)
    last_d1, = ax_last.plot([], [], color=COR_D1, label="Sensor X (d1)", **kw)
    last_d2, = ax_last.plot([], [], color=COR_D2, label="Sensor Y (d2)", **kw)
    ax_live.legend(loc="upper right", fontsize=9)

    # Painel de informacoes
    ax_info.text(0.5, 0.97, "RESULTADO", ha="center", va="top",
                 fontsize=11, color=COR_NEUTRA, transform=ax_info.transAxes)

    txt_gesto = ax_info.text(0.5, 0.86, "aguardando...", ha="center",
                             va="center", fontsize=24, fontweight="bold",
                             color=COR_NEUTRA, transform=ax_info.transAxes)
    txt_mov = ax_info.text(0.5, 0.74, "", ha="center", va="center",
                           fontsize=13, transform=ax_info.transAxes)
    txt_margem = ax_info.text(0.5, 0.68, "", ha="center", va="center",
                              fontsize=13, transform=ax_info.transAxes)

    ax_info.text(0.04, 0.58, "HISTORICO", ha="left", va="top",
                 fontsize=10, color=COR_NEUTRA, transform=ax_info.transAxes)
    txt_hist = ax_info.text(0.04, 0.54, "", ha="left", va="top",
                            fontsize=10, family="monospace",
                            transform=ax_info.transAxes)

    txt_status = fig.text(0.01, 0.012, "", fontsize=9, color=COR_NEUTRA)

    def atualizar(_frame):
        s = estado.snapshot()

        # Graficos
        live_d1.set_data(s["t"], s["d1"])
        live_d2.set_data(s["t"], s["d2"])
        last_d1.set_data(s["ult_t"], s["ult_d1"])
        last_d2.set_data(s["ult_t"], s["ult_d2"])

        t_atual = s["t"][-1] if s["t"] else 0
        ax_live.set_title(
            f"Janela atual  -  {t_atual / 1000:.1f} / {JANELA_MS / 1000:.1f} s",
            loc="left", fontsize=11,
        )

        # Resultado
        if s["gesto"] is None:
            txt_gesto.set_text(
                "so sensores" if s["modo_coleta"] else "aguardando..."
            )
            txt_gesto.set_color(COR_NEUTRA)
            txt_mov.set_text("")
            txt_margem.set_text("")
            ax_last.set_title("Ultima janela concluida", loc="left",
                              fontsize=11)
        else:
            reconhecido = s["movimento"] and s["gesto"] != "nenhum"
            cor = COR_OK if reconhecido else COR_NEUTRA

            txt_gesto.set_text(s["gesto"])
            txt_gesto.set_color(cor)
            txt_mov.set_text(
                "Movimento: " + ("SIM" if s["movimento"] else "NAO")
            )
            txt_mov.set_color(COR_OK if s["movimento"] else COR_NEUTRA)
            txt_margem.set_text(f"Margem: {s['margem']}")
            ax_last.set_title(
                f"Ultima janela concluida  -  #{s['total']}: {s['gesto']}",
                loc="left", fontsize=11, color=cor,
            )

        linhas = [
            f"{n:03d}  {g[:14]:<14} {'mov' if m else '---'}  {mg:>5}"
            for n, g, m, mg in s["historico"]
        ]
        txt_hist.set_text("\n".join(linhas))

        # Rodape: conexao + diagnostico das linhas recebidas
        status = s["status"]
        if s["ok"] > 0:
            status += f"  |  {s['ok']} linhas ok"
            if s["modo_coleta"]:
                status += " (firmware de coleta: sem classificacao)"
        elif s["ignoradas"] > 0:
            status += (
                f"  |  ATENCAO: {s['ignoradas']} linhas recebidas, "
                f"nenhuma reconhecida. Ultima: {s['ultima_ignorada'][:40]!r}"
            )
        else:
            status += "  |  nenhuma linha recebida ainda"

        txt_status.set_text(status)

    return fig, atualizar


# =============================================================================
# MAIN
# =============================================================================

def main():
    ap = argparse.ArgumentParser(description="Monitor de gestos ESP32-S3")
    ap.add_argument("--porta", default=PORTA_PADRAO,
                    help=f"porta serial (padrao: {PORTA_PADRAO})")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--listar", action="store_true",
                    help="lista as portas seriais e sai")
    ap.add_argument("--demo", action="store_true",
                    help="usa dados simulados (nao precisa do ESP32)")
    args = ap.parse_args()

    estado = Estado()
    parar = threading.Event()

    if args.demo:
        alvo = threading.Thread(target=thread_demo,
                                args=(estado, parar), daemon=True)
    else:
        try:
            import serial  # noqa: F401
            from serial.tools import list_ports
        except ImportError:
            sys.exit("pyserial nao instalado. Rode: pip install pyserial")

        if args.listar:
            for p in list_ports.comports():
                print(f"{p.device:<15} {p.description}")
            return

        porta = args.porta

        estado.status = f"Conectando em {porta}..."
        alvo = threading.Thread(target=thread_serial,
                                args=(porta, args.baud, estado, parar),
                                daemon=True)

    alvo.start()

    fig, atualizar = criar_interface(estado)
    anim = FuncAnimation(fig, atualizar,  # noqa: F841
                         interval=INTERVALO_ATUALIZACAO_MS,
                         cache_frame_data=False)

    try:
        plt.show()
    finally:
        parar.set()


if __name__ == "__main__":
    main()