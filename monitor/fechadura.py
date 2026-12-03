#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Fechadura gestual - interface Mario-core
Aplicacao separada do monitor_gestos.py. Nao altera nem substitui o monitor.

Protocolo recebido do ESP32:
    D,tempo_ms,d1,d2          (leituras, ~14 Hz: alimentam o indicador da janela do gesto)
    G,gesto,movimento,margem  (resultado de um gesto)

Protocolo enviado ao ESP32 quando a senha esta correta:
    B

O firmware do ESP32 devera ler a linha "B" e acionar o buzzer.
"""

import argparse
import math
import os
import random
import threading
import time
import tkinter as tk
from array import array
from collections import deque

try:
    import pygame
except ImportError:
    pygame = None

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial = None
    list_ports = None


# ---------------------------------------------------------------------------
# CONFIGURACAO
# ---------------------------------------------------------------------------

BAUD_PADRAO = 115200
PORTA_PADRAO = "/dev/ttyACM0"

# A senha gestual definida para o projeto.
SENHA = ["O", "L", "I"]

# A classe "nenhum" significa que nao ha gesto reconhecido.
CLASSE_NEUTRA = "nenhum"

# Ajuste os nomes abaixo se o firmware enviar outra grafia.
CLASSES_VALIDAS = {"O", "L", "I", CLASSE_NEUTRA}

# ---- Regras do controlador da senha ----------------------------------------
# Margem minima para aceitar um gesto (0 = nao rejeita nenhum). Na validacao, os acertos
# tiveram margem de 1663 a 21901 e os erros ate 5412: um limiar alto rejeita acertos.
MARGEM_MIN_PADRAO = 0
# Intervalo minimo entre dois gestos contados (evita contar a mesma linha G duas vezes).
INTERVALO_MIN_GESTOS_S = 0.8
# Tempo que a mensagem de "senha incorreta" fica na tela antes de reiniciar.
TEMPO_NEGADO_S = 3.0

# ---- Indicador da janela do gesto (so guia visual; quem decide e o firmware) --
# Espelha o detector do firmware: movimento = deslocamento > 3 cm nas ultimas 8 leituras
# (mediana causal de 3); o gesto termina apos 6 avaliacoes seguidas sem movimento.
PERIODO_MS = 70
DIST_MIN_CM = 2.0                          # faixa valida dos sensores (igual ao firmware)
DIST_MAX_CM = 20.0
DESLOC_MIN_CM = 3.0
JANELA_MOV = 8
QUIETO_AVALIACOES = 6
BUFFER_LEITURAS = 96                      # o firmware guarda no maximo 96 leituras (~6,7 s)
# Faixa "ideal" da barra, em segundos de movimento detectado. Veio da duracao dos 61 gestos
# reais gravados (UMA sessao): I ~1,4 s, L ~1,9 s, O ~2,2 s no recorte do dataset, 90% entre
# ~1,2 s e ~2,6 s. O recorte do dataset inclui cerca de 9 leituras (~0,6 s) que a barra nao
# conta (ela comeca quando o movimento e detectado), entao descontei ~0,6 s: ~0,6 a ~2,0 s.
# E uma ESTIMATIVA: com o ESP, confira a duracao que a barra mostra nos gestos certos e ajuste.
FAIXA_IDEAL_S = (0.6, 2.0)
SEM_LEITURAS_S = 1.5                      # sem linhas D por esse tempo = "sem dados"

# Mario-core: blocos, moedas, cogumelos e cores vivas.
CORES = {
    "ceu": "#69C9F0",
    "ceu_claro": "#A7E7FF",
    "azul": "#2377D3",
    "azul_escuro": "#174B91",
    "vermelho": "#E83B32",
    "vermelho_escuro": "#A92724",
    "amarelo": "#FFD447",
    "amarelo_escuro": "#D99A16",
    "verde": "#42B649",
    "verde_escuro": "#287B36",
    "marrom": "#8A4D2B",
    "marrom_escuro": "#56301F",
    "creme": "#FFF4D6",
    "branco": "#FFFFFF",
    "texto": "#26364A",
    "cinza": "#64748B",
    "erro": "#C62828",
}


# ---- Audio (tudo sintetizado em codigo: nao precisa baixar nada) ----------------
VOLUME_MUSICA = 0.30
VOLUME_MUSICA_ABAFADA = 0.08       # durante a vinheta de sucesso
VOLUME_EFEITOS = 0.90
TAXA_AUDIO = 22050
BPM_MUSICA = 140
TEMPO_SUCESSO_S = 8.0              # a porta "reabre o cadeado" sozinha depois desse tempo

# Trilha ORIGINAL (nao e o tema de nenhum jogo), 8 compassos em Do maior, em loop.
# Cada item: (nota, duracao em colcheias). None = pausa.
MELODIA = [
    # A
    ("E5", 2), ("G5", 1), ("E5", 1), ("D5", 2), ("C5", 2),
    ("C5", 2), ("E5", 1), ("C5", 1), ("B4", 2), ("A4", 2),
    ("A4", 2), ("C5", 1), ("A4", 1), ("G4", 2), ("F4", 2),
    ("G4", 1), ("B4", 1), ("D5", 2), ("G5", 2), (None, 2),
    # B
    ("G5", 2), ("E5", 1), ("G5", 1), ("C6", 2), ("G5", 2),
    ("E5", 1), ("G5", 1), ("B5", 2), ("G5", 2), ("E5", 2),
    ("A5", 2), ("F5", 1), ("A5", 1), ("G5", 2), ("F5", 2),
    ("D5", 1), ("F5", 1), ("D5", 1), ("B4", 1), ("G4", 4),
]
# Baixo: raiz e quinta, uma por tempo (2 colcheias), um compasso por acorde.
ACORDES = [("C3", "G3"), ("A2", "E3"), ("F2", "C3"), ("G2", "D3"),
           ("C3", "G3"), ("E2", "B2"), ("F2", "C3"), ("G2", "D3")]



# ---------------------------------------------------------------------------
# SINTESE DE AUDIO (funcoes puras: nao dependem de pygame nem de tkinter)
# ---------------------------------------------------------------------------

def nota_hz(nome):
    """'A4' -> 440.0; aceita sustenido ('F#4')."""
    base = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
    resto = nome[1:]
    alteracao = 0
    if resto.startswith("#"):
        alteracao, resto = 1, resto[1:]
    semitons = base[nome[0]] + alteracao + 12 * (int(resto) - 4) - 9
    return 440.0 * 2 ** (semitons / 12)


def tons(sequencia, amplitude=10500, pausa=0.025, taxa=TAXA_AUDIO):
    """Onda quadrada: sequencia = [(frequencia_hz, duracao_s), ...] (frequencia 0 = silencio)."""
    amostras = array("h")
    for frequencia, duracao in sequencia:
        n = int(taxa * duracao)
        for i in range(n):
            if frequencia > 0:
                t = i / taxa
                envelope = max(0.0, min(1.0, i / 180, (n - i) / 350))
                valor = 1.0 if math.sin(2 * math.pi * frequencia * t) >= 0 else -1.0
                amostras.append(int(amplitude * valor * envelope))
            else:
                amostras.append(0)
        amostras.extend(array("h", [0] * int(taxa * pausa)))
    return amostras


def sintetizar_trilha(taxa=TAXA_AUDIO, bpm=BPM_MUSICA):
    """Gera o loop da trilha (melodia em pulso 25%, baixo triangular e chimbal de ruido)."""
    colcheia = 60.0 / bpm / 2
    total_colcheias = sum(d for _, d in MELODIA)
    n_total = int(round(total_colcheias * colcheia * taxa))
    buf = [0.0] * n_total

    def inicio(c):                          # amostra em que comeca a colcheia c
        return int(round(c * colcheia * taxa))

    # melodia
    c = 0
    for nome, dur in MELODIA:
        a, b = inicio(c), inicio(c + dur)
        if nome:
            passo = nota_hz(nome) / taxa
            fase = 0.0
            n = b - a
            for i in range(n):
                fase += passo
                v = 1.0 if (fase % 1.0) < 0.25 else -1.0
                env = min(1.0, i / 120, (n - i) / 300) * (1.0 - 0.45 * i / n)
                buf[a + i] += 0.20 * v * max(0.0, env)
        c += dur

    # baixo: raiz e quinta, 2 colcheias cada, 4 por compasso
    c = 0
    for raiz, quinta in ACORDES:
        for nome in (raiz, quinta, raiz, quinta):
            a, b = inicio(c), inicio(c + 2)
            passo = nota_hz(nome) / taxa
            fase = 0.0
            n = b - a
            for i in range(n):
                fase += passo
                v = 4 * abs((fase % 1.0) - 0.5) - 1.0
                env = min(1.0, i / 120, (n - i) / 400)
                buf[a + i] += 0.28 * v * max(0.0, env)
            c += 2

    # chimbal: ruido curto nas colcheias de contratempo
    rng = random.Random(7)
    for c in range(1, total_colcheias, 2):
        a = inicio(c)
        n = int(0.03 * taxa)
        for i in range(n):
            if a + i < n_total:
                buf[a + i] += 0.07 * (rng.random() * 2 - 1) * (1 - i / n)

    pico = max(abs(v) for v in buf) or 1.0
    escala = 0.6 * 32767 / pico
    return array("h", [int(v * escala) for v in buf])


# ---------------------------------------------------------------------------
# INDICADOR DA JANELA DO GESTO
# ---------------------------------------------------------------------------

class GuiaJanela:
    """Acompanha as leituras D so para GUIAR o usuario (nao decide nada).

    Replica a regra do detector do firmware: movimento = deslocamento > 3 cm nas ultimas
    8 leituras (mediana causal de 3); o gesto termina apos 6 avaliacoes sem movimento.
    O tempo mostrado comeca quando o movimento e detectado, ~0,3 s depois de a mao comecar
    a se mexer, entao e uma aproximacao. Se o detector do firmware mudar, ajuste as constantes
    no topo do arquivo.
    """
    SEM_DADOS = "sem_dados"
    OCIOSO = "ocioso"
    GRAVANDO = "gravando"
    FINALIZANDO = "finalizando"
    PROCESSANDO = "processando"
    RESULTADO = "resultado"

    ESCALA_S = 3.0                  # a barra vai de 0 a 3 s
    TEMPO_RESULTADO_S = 1.4
    TEMPO_PROCESSANDO_MAX_S = 2.0

    def __init__(self):
        self.reiniciar()

    def reiniciar(self):
        self.estado = self.SEM_DADOS
        self.ult = [None, None]
        self.bx = deque(maxlen=3)
        self.by = deque(maxlen=3)
        self.jx = deque(maxlen=JANELA_MOV)
        self.jy = deque(maxlen=JANELA_MOV)
        self.t_inicio = None
        self.t_ult_mov = None
        self.quietos = 0
        self.chegada = None
        self.t_estado = 0.0
        self.texto_resultado = ""
        self.ok_resultado = False

    @staticmethod
    def _mediana3(fila):
        v = sorted(fila)
        return v[len(v) // 2]

    def alimentar(self, t_ms, d1, d2, agora):
        self.chegada = agora
        if d1 > 0:
            self.ult[0] = d1
        if d2 > 0:
            self.ult[1] = d2
        if self.ult[0] is None or self.ult[1] is None:
            return
        if self.estado == self.SEM_DADOS:
            self.estado = self.OCIOSO

        self.bx.append(self.ult[0])
        self.by.append(self.ult[1])
        self.jx.append(self._mediana3(self.bx))
        self.jy.append(self._mediana3(self.by))

        if self.estado in (self.RESULTADO, self.PROCESSANDO):
            return
        if len(self.jx) < JANELA_MOV:
            return

        deslocamento = max(max(self.jx) - min(self.jx), max(self.jy) - min(self.jy))
        movimento = deslocamento > DESLOC_MIN_CM + 1e-4

        if self.estado == self.OCIOSO:
            if movimento:
                self.estado = self.GRAVANDO
                self.t_inicio = t_ms
                self.t_ult_mov = t_ms
                self.quietos = 0
        else:                                   # GRAVANDO ou FINALIZANDO
            if movimento:
                self.estado = self.GRAVANDO
                self.t_ult_mov = t_ms
                self.quietos = 0
            else:
                self.quietos += 1
                self.estado = self.FINALIZANDO
                if self.quietos >= QUIETO_AVALIACOES:
                    self.estado = self.PROCESSANDO
                    self.t_estado = agora

    def resultado(self, gesto, reconhecido, agora):
        """Chamado quando chega a linha G."""
        self.estado = self.RESULTADO
        self.t_estado = agora
        self.ok_resultado = reconhecido
        self.texto_resultado = (f"RECONHECIDO: {gesto}" if reconhecido
                                else "GESTO NÃO RECONHECIDO")
        self.quietos = 0

    def atualizar_tempo(self, agora):
        if self.estado == self.RESULTADO and agora - self.t_estado > self.TEMPO_RESULTADO_S:
            self.estado = self.OCIOSO
        elif (self.estado == self.PROCESSANDO
              and agora - self.t_estado > self.TEMPO_PROCESSANDO_MAX_S):
            self.estado = self.OCIOSO
        if (self.chegada is None or agora - self.chegada > SEM_LEITURAS_S) \
                and self.estado not in (self.RESULTADO,):
            self.estado = self.SEM_DADOS
            self.ult = [None, None]

    def duracao_s(self):
        if self.t_inicio is None or self.t_ult_mov is None:
            return 0.0
        return max(0.0, (self.t_ult_mov - self.t_inicio) / 1000.0)

    def fotografia(self, agora):
        """Tudo que a tela precisa para desenhar a barra."""
        self.atualizar_tempo(agora)
        e = self.estado
        f = {"estado": e, "progresso_s": 0.0, "cor": "cinza", "texto": "", "dica": ""}
        if e == self.SEM_DADOS:
            f.update(texto="SEM LEITURAS DOS SENSORES", dica="confira o ESP32 e a porta serial")
        elif e == self.OCIOSO:
            f.update(cor="azul", texto="PRONTO — DESENHE O GESTO",
                     dica=f"mão a {DIST_MIN_CM:.0f}–{DIST_MAX_CM:.0f} cm dos sensores")
        elif e == self.GRAVANDO:
            d = self.duracao_s()
            if d < FAIXA_IDEAL_S[0]:
                cor, dica = "amarelo", "continue o gesto"
            elif d <= FAIXA_IDEAL_S[1]:
                cor, dica = "verde", "boa duração: termine o gesto"
            else:
                cor, dica = "vermelho", "longo demais: termine agora"
            f.update(cor=cor, texto=f"GRAVANDO  {d:.1f} s", dica=dica, progresso_s=d)
        elif e == self.FINALIZANDO:
            f.update(cor="azul", texto="PARE A MÃO E AGUARDE…",
                     dica=f"lendo o gesto ({self.quietos}/{QUIETO_AVALIACOES})",
                     progresso_s=self.duracao_s())
        elif e == self.PROCESSANDO:
            f.update(cor="amarelo", texto="PROCESSANDO…", dica="a rede está classificando",
                     progresso_s=self.duracao_s())
        else:
            f.update(cor="verde" if self.ok_resultado else "vermelho",
                     texto=self.texto_resultado, progresso_s=self.duracao_s())
        return f


# Duracao do movimento simulado no modo demo (escolhida para a barra mostrar ~0,8 / 1,3 / 1,6 s,
# a duracao tipica de I / L / O na medida da barra).
DEMO_DURACAO_S = {"I": 0.55, "L": 1.05, "O": 1.35}
DEMO_QUIETO_LEITURAS = JANELA_MOV + QUIETO_AVALIACOES + 2


class FechaduraMario:
    def __init__(self, root, porta, baud, demo=False, margem_min=MARGEM_MIN_PADRAO,
                 dica=False, ocultar_senha=False, rearme_nenhum=False,
                 musica=None, sem_musica=False):
        self.root = root
        self.porta = porta
        self.baud = baud
        self.demo = demo
        self.margem_min = margem_min
        self.dica = dica
        self.ocultar_senha = ocultar_senha
        self.rearme_nenhum = rearme_nenhum
        self.relogio = time.monotonic

        self.parar = threading.Event()
        self.fila_eventos = []
        self.lock_fila = threading.Lock()
        self.serial_obj = None

        self.guia = GuiaJanela()
        self._chave_guia = None
        self._id_reinicio = None
        self._sim = None
        self._demo_t = 0

        self.sequencia = []
        self.aguardando_rearme = False
        self.t_ultimo_gesto = -1e9
        self.ultimo_gesto = None
        self.ultimo_movimento = False
        self.margem = None
        self.total_recebido = 0
        self.estado = "aguardando"
        self.mensagem = "Faça o primeiro gesto para começar!"
        self.cor_mensagem = CORES["texto"]
        self.animacao = 0
        self.fechado = False

        self.audio_disponivel = False
        self.som_ligado = not sem_musica
        self.musica_snd = None
        self._musica_buffer = None
        self._musica_arquivo = False
        self._sfx = {}
        if pygame is not None:
            try:
                pygame.mixer.init(frequency=TAXA_AUDIO, size=-16, channels=1)
                self.audio_disponivel = True
            except Exception:
                self.audio_disponivel = False

        self._montar_janela()
        self._desenhar()
        self._preparar_audio(musica)

        if self.demo:
            self.status = "MODO DEMONSTRAÇÃO — gestos simulados"
            self._atualizar_status()
            self.root.after(PERIODO_MS, self._tick_demo)
        else:
            self.status = f"Conectando em {self.porta}..."
            self._atualizar_status()
            self.thread = threading.Thread(
                target=self._thread_serial, daemon=True
            )
            self.thread.start()

        self.root.after(80, self._processar_fila)
        self.root.protocol("WM_DELETE_WINDOW", self.fechar)

    # -----------------------------------------------------------------------
    # INTERFACE
    # -----------------------------------------------------------------------

    def _montar_janela(self):
        self.root.title("Super Gesture Bros. | Fechadura gestual")
        self.root.geometry("1000x720")
        self.root.minsize(820, 620)
        self.root.configure(bg=CORES["ceu"])

        topo = tk.Frame(self.root, bg=CORES["azul_escuro"], height=76)
        topo.pack(fill="x")
        topo.pack_propagate(False)

        tk.Label(
            topo, text="★ SUPER GESTURE BROS. ★",
            bg=CORES["azul_escuro"], fg=CORES["amarelo"],
            font=("DejaVu Sans", 21, "bold")
        ).pack(pady=(12, 0))

        tk.Label(
            topo, text="UMA SENHA • TRÊS GESTOS • UM DESBLOQUEIO",
            bg=CORES["azul_escuro"], fg=CORES["branco"],
            font=("DejaVu Sans", 9, "bold")
        ).pack()

        self.canvas = tk.Canvas(
            self.root, bg=CORES["ceu"], highlightthickness=0
        )
        self.canvas.pack(fill="both", expand=True, padx=18, pady=(12, 4))
        self.canvas.bind("<Configure>", lambda _e: self._desenhar())

        rodape = tk.Frame(self.root, bg=CORES["azul_escuro"], height=48)
        rodape.pack(fill="x", side="bottom")
        rodape.pack_propagate(False)

        self.status_label = tk.Label(
            rodape, text="", bg=CORES["azul_escuro"],
            fg=CORES["branco"], font=("DejaVu Sans", 9)
        )
        self.status_label.pack(side="left", padx=14, pady=12)

        botoes = tk.Frame(rodape, bg=CORES["azul_escuro"])
        botoes.pack(side="right", padx=10)

        self.botao_som = tk.Button(
            botoes, text="", command=self.alternar_som,
            bg=CORES["verde"], fg=CORES["branco"],
            activebackground=CORES["verde_escuro"],
            relief="flat", font=("DejaVu Sans", 9, "bold"),
            padx=12, pady=5
        )
        self.botao_som.pack(side="left", padx=4)
        self._atualizar_botao_som()

        tk.Button(
            botoes, text="REINICIAR", command=self.reiniciar,
            bg=CORES["amarelo"], fg=CORES["texto"],
            activebackground=CORES["amarelo_escuro"],
            relief="flat", font=("DejaVu Sans", 9, "bold"),
            padx=12, pady=5
        ).pack(side="left", padx=4)

        tk.Button(
            botoes, text="SAIR", command=self.fechar,
            bg=CORES["vermelho"], fg=CORES["branco"],
            activebackground=CORES["vermelho_escuro"],
            relief="flat", font=("DejaVu Sans", 9, "bold"),
            padx=12, pady=5
        ).pack(side="left", padx=4)

    def _bloco(self, x, y, tamanho, cor, contorno=None):
        self.canvas.create_rectangle(
            x, y, x + tamanho, y + tamanho,
            fill=cor, outline=contorno or cor, width=2
        )

    def _desenhar_cenario(self, largura, altura):
        c = self.canvas
        # Nuvens pixeladas
        for x, y in [(70, 95), (largura - 210, 125), (largura - 360, 70)]:
            for dx, dy in [(20, 0), (0, 18), (20, 18), (40, 18), (60, 18)]:
                self._bloco(x + dx, y + dy, 22, CORES["branco"])

        # Chao em blocos
        y_chao = altura - 62
        c.create_rectangle(
            0, y_chao, largura, altura,
            fill=CORES["verde"], outline=CORES["verde"]
        )
        for x in range(0, largura, 42):
            c.create_rectangle(
                x, y_chao + 9, x + 40, altura,
                fill=CORES["verde_escuro"], outline=CORES["verde_escuro"]
            )
            c.create_rectangle(
                x + 3, y_chao + 3, x + 38, y_chao + 8,
                fill=CORES["amarelo"], outline=CORES["amarelo"]
            )

        # Blocos de pergunta decorativos
        for x, y in [(largura * 0.12, altura * 0.43),
                     (largura * 0.82, altura * 0.35)]:
            self._bloco(x, y, 42, CORES["amarelo"], CORES["amarelo_escuro"])
            c.create_text(
                x + 21, y + 20, text="?",
                fill=CORES["marrom"], font=("DejaVu Sans", 22, "bold")
            )

    def _desenhar_cadeado(self, centro_x, centro_y, aberto=False):
        c = self.canvas
        # Arco do cadeado em pixels
        if aberto:
            c.create_line(
                centro_x - 28, centro_y - 20,
                centro_x - 28, centro_y - 58,
                centro_x - 5, centro_y - 76,
                centro_x + 18, centro_y - 58,
                fill=CORES["marrom_escuro"], width=13,
                capstyle="projecting", joinstyle="miter"
            )
        else:
            c.create_line(
                centro_x - 28, centro_y - 20,
                centro_x - 28, centro_y - 58,
                centro_x, centro_y - 78,
                centro_x + 28, centro_y - 58,
                centro_x + 28, centro_y - 20,
                fill=CORES["marrom_escuro"], width=13,
                capstyle="projecting", joinstyle="miter"
            )

        c.create_rectangle(
            centro_x - 57, centro_y - 28,
            centro_x + 57, centro_y + 65,
            fill=CORES["amarelo"], outline=CORES["amarelo_escuro"],
            width=5
        )
        c.create_oval(
            centro_x - 9, centro_y + 1,
            centro_x + 9, centro_y + 19,
            fill=CORES["marrom"], outline=CORES["marrom"]
        )
        c.create_rectangle(
            centro_x - 5, centro_y + 14,
            centro_x + 5, centro_y + 39,
            fill=CORES["marrom"], outline=CORES["marrom"]
        )

    def _desenhar_guia(self, cx):
        """Barra da janela do gesto: mostra quando desenhar, quanto falta e quando parar."""
        c = self.canvas
        foto = self.guia.fotografia(self.relogio())
        cor = CORES[foto["cor"]]
        x0, x1 = cx - 285, cx + 285
        y0, y1 = 52, 88
        c.create_rectangle(x0, y0, x1, y1, fill=CORES["branco"],
                           outline=CORES["azul_escuro"], width=3)
        c.create_text(x0 + 12, y0 + 10, anchor="w", text=foto["texto"], fill=cor,
                      font=("DejaVu Sans", 10, "bold"))
        c.create_text(x1 - 12, y0 + 10, anchor="e", text=foto["dica"],
                      fill=CORES["cinza"], font=("DejaVu Sans", 8))

        tx0, tx1 = x0 + 10, x1 - 10
        ty0, ty1 = y0 + 21, y0 + 31

        def px(segundos):
            return tx0 + (tx1 - tx0) * min(segundos / GuiaJanela.ESCALA_S, 1.0)

        c.create_rectangle(tx0, ty0, tx1, ty1, fill="#D6DCE4", outline="#D6DCE4")
        c.create_rectangle(px(FAIXA_IDEAL_S[0]), ty0, px(FAIXA_IDEAL_S[1]), ty1,
                           fill="#BFE8C0", outline="#BFE8C0")
        if foto["progresso_s"] > 0:
            c.create_rectangle(tx0, ty0, px(foto["progresso_s"]), ty1, fill=cor, outline=cor)
        for marca in FAIXA_IDEAL_S:
            c.create_line(px(marca), ty0 - 3, px(marca), ty1 + 3,
                          fill=CORES["verde_escuro"], width=2)

    def _desenhar(self):
        if not hasattr(self, "canvas"):
            return

        c = self.canvas
        c.delete("all")
        largura = max(c.winfo_width(), 600)
        altura = max(c.winfo_height(), 420)
        self._desenhar_cenario(largura, altura)

        c.create_text(
            largura / 2, 30, text="FASE 1-1: A PORTA SECRETA",
            fill=CORES["azul_escuro"],
            font=("DejaVu Sans", 13, "bold")
        )
        self._desenhar_guia(largura / 2)

        # Cartao principal
        cx = largura / 2
        cy = altura * 0.47
        c.create_rectangle(
            cx - 285, cy - 165, cx + 285, cy + 178,
            fill=CORES["creme"], outline=CORES["azul_escuro"], width=5
        )

        aberto = self.estado == "sucesso"
        negado = self.estado == "negado"
        self._desenhar_cadeado(cx, cy - 36, aberto=aberto)

        if aberto or negado:
            # Aviso grande: certo ou errado
            cor_faixa = CORES["verde"] if aberto else CORES["erro"]
            c.create_rectangle(
                cx - 255, cy + 66, cx + 255, cy + 134,
                fill=cor_faixa, outline=CORES["azul_escuro"], width=4
            )
            c.create_text(
                cx, cy + 90,
                text="✓ SENHA CORRETA — ACESSO LIBERADO" if aberto
                else "✗ SENHA INCORRETA — ACESSO NEGADO",
                fill=CORES["branco"], font=("DejaVu Sans", 14, "bold")
            )
            lido = " · ".join(self.sequencia)
            c.create_text(
                cx, cy + 116,
                text=f"Gestos lidos: {lido}" if aberto
                else f"Gestos lidos: {lido}   (a porta continua trancada)",
                fill=CORES["branco"], font=("DejaVu Sans", 9, "bold")
            )
        else:
            c.create_text(
                cx, cy + 93, text="ENCONTRE A SEQUÊNCIA",
                fill=CORES["azul_escuro"], font=("DejaVu Sans", 17, "bold")
            )
            c.create_text(
                cx, cy + 120, text="Faça os gestos na ordem correta.",
                fill=CORES["texto"], font=("DejaVu Sans", 10)
            )

        # Indicadores: guia (senha) antes de ler; gesto lido depois
        inicio = cx - 105
        for i, letra in enumerate(SENHA):
            x = inicio + i * 105
            lido = self.sequencia[i] if i < len(self.sequencia) else None
            if lido is None:
                cor = CORES["branco"]
                texto = "?" if self.ocultar_senha else letra
                cor_texto = CORES["azul_escuro"]
            else:
                texto = lido
                cor_texto = CORES["branco"]
                if aberto or negado or self.dica:
                    cor = CORES["verde"] if lido == letra else CORES["erro"]
                else:
                    cor = CORES["amarelo_escuro"]      # lido, ainda sem veredito
            c.create_rectangle(
                x - 34, cy + 143, x + 34, cy + 197,
                fill=cor, outline=CORES["azul_escuro"], width=3
            )
            c.create_text(
                x, cy + 170, text=texto, fill=cor_texto,
                font=("DejaVu Sans", 21, "bold")
            )

        # Moedas indicam progresso
        for i in range(len(SENHA)):
            x = cx - 66 + i * 66
            cor = CORES["amarelo"] if i < len(self.sequencia) else "#D6DCE4"
            c.create_oval(
                x - 12, cy - 151, x + 12, cy - 127,
                fill=cor, outline=CORES["amarelo_escuro"], width=2
            )
            c.create_text(
                x, cy - 139, text="$", fill=CORES["marrom"],
                font=("DejaVu Sans", 10, "bold")
            )

        c.create_text(
            cx, altura - 91, text=self.mensagem,
            fill=self.cor_mensagem,
            font=("DejaVu Sans", 12, "bold")
        )

        gesto_texto = self.ultimo_gesto if self.ultimo_gesto else "—"
        margem_texto = f" (margem {self.margem})" if self.margem is not None else ""
        c.create_text(
            cx, altura - 66,
            text=f"Último reconhecimento: {gesto_texto}{margem_texto}",
            fill=CORES["azul_escuro"],
            font=("DejaVu Sans", 9)
        )

    def _atualizar_status(self):
        if hasattr(self, "status_label"):
            modo = "DEMO" if self.demo else self.status
            self.status_label.configure(text=modo)

    def _atualizar_botao_som(self):
        if hasattr(self, "botao_som"):
            self.botao_som.configure(
                text="SOM: LIGADO" if self.som_ligado else "SOM: DESLIGADO",
                bg=CORES["verde"] if self.som_ligado else CORES["cinza"]
            )

    # -----------------------------------------------------------------------
    # SERIAL: a thread apenas recebe dados e coloca eventos na fila.
    # A interface Tkinter e atualizada pela thread principal.
    # -----------------------------------------------------------------------

    def _adicionar_evento(self, evento):
        with self.lock_fila:
            self.fila_eventos.append(evento)

    def _thread_serial(self):
        while not self.parar.is_set():
            try:
                with serial.Serial(
                    self.porta, self.baud, timeout=1,
                    write_timeout=1
                ) as ser:
                    self.serial_obj = ser
                    self._adicionar_evento(("status", f"Conectado: {self.porta}"))
                    while not self.parar.is_set():
                        bruto = ser.readline()
                        if not bruto:
                            continue
                        linha = bruto.decode("utf-8", errors="ignore").strip()
                        if linha:
                            self._interpretar_linha(linha, ser)
            except Exception as erro:
                self.serial_obj = None
                self._adicionar_evento(("status", f"Sem conexão: {erro}"))
                time.sleep(1)

    def _interpretar_linha(self, linha, ser):
        partes = linha.split(",")

        if len(partes) == 4 and partes[0] == "D":
            try:
                self._adicionar_evento(
                    ("leitura", float(partes[1]), float(partes[2]), float(partes[3]))
                )
            except ValueError:
                pass
            return

        if len(partes) == 4 and partes[0] == "G":
            gesto = partes[1].strip()
            movimento = partes[2].strip() == "1"
            try:
                margem = int(partes[3])
            except ValueError:
                margem = 0

            if gesto in CLASSES_VALIDAS:
                self._adicionar_evento(
                    ("gesto", gesto, movimento, margem)
                )

    def _processar_fila(self):
        eventos = []
        with self.lock_fila:
            eventos, self.fila_eventos = self.fila_eventos, []

        for evento in eventos:
            if evento[0] == "status":
                self.status = evento[1]
                self._atualizar_status()
            elif evento[0] == "leitura":
                self.guia.alimentar(evento[1], evento[2], evento[3], self.relogio())
            elif evento[0] == "gesto":
                self._receber_gesto(evento[1], evento[2], evento[3])

        # musica gerada em segundo plano: toca assim que ficar pronta (thread principal)
        if self._musica_buffer is not None and self.musica_snd is None:
            self._iniciar_musica_sintetizada()

        # redesenha so quando o indicador mudou (evita piscar a tela toda a cada 80 ms)
        foto = self.guia.fotografia(self.relogio())
        chave = (foto["estado"], foto["texto"], round(foto["progresso_s"], 1))
        if chave != self._chave_guia:
            self._chave_guia = chave
            self._desenhar()

        if not self.fechado:
            self.root.after(80, self._processar_fila)

    # -----------------------------------------------------------------------
    # AUDIO
    # -----------------------------------------------------------------------

    def _preparar_audio(self, musica):
        if not self.audio_disponivel:
            return
        try:
            self._sfx["bip"] = pygame.mixer.Sound(
                buffer=tons([(880, 0.05), (1175, 0.07)], amplitude=8000).tobytes())
            self._sfx["erro"] = pygame.mixer.Sound(
                buffer=tons([(311, 0.16), (233, 0.16), (156, 0.30)], amplitude=9000).tobytes())
            self._sfx["vinheta"] = pygame.mixer.Sound(
                buffer=tons([(f, 0.115) for f in (659, 784, 988, 1319, 1047, 1319)]).tobytes())
        except Exception:
            self._sfx = {}

        if musica:
            try:
                pygame.mixer.music.load(musica)
                pygame.mixer.music.set_volume(VOLUME_MUSICA if self.som_ligado else 0.0)
                pygame.mixer.music.play(-1)
                self._musica_arquivo = True
                return
            except Exception as erro:
                self.mensagem = f"Não consegui tocar '{os.path.basename(musica)}': {erro}"
        # trilha sintetizada: gerada em segundo plano para nao travar a abertura da janela
        threading.Thread(target=self._gerar_musica, daemon=True).start()

    def _gerar_musica(self):
        try:
            self._musica_buffer = sintetizar_trilha()
        except Exception:
            self._musica_buffer = None

    def _iniciar_musica_sintetizada(self):
        try:
            self.musica_snd = pygame.mixer.Sound(buffer=self._musica_buffer.tobytes())
            self.musica_snd.set_volume(VOLUME_MUSICA if self.som_ligado else 0.0)
            self.musica_snd.play(loops=-1)
        except Exception:
            self.musica_snd = False        # nao tenta de novo

    def _volume_musica(self, volume):
        if not self.audio_disponivel:
            return
        volume = volume if self.som_ligado else 0.0
        try:
            if self._musica_arquivo:
                pygame.mixer.music.set_volume(volume)
            elif self.musica_snd:
                self.musica_snd.set_volume(volume)
        except Exception:
            pass

    def _tocar(self, nome):
        """Efeito sonoro; sem pygame/audio, usa o 'beep' do sistema nos eventos importantes."""
        if not self.som_ligado:
            return
        som = self._sfx.get(nome)
        if som is not None:
            try:
                som.set_volume(VOLUME_EFEITOS)
                som.play()
                return
            except Exception:
                pass
        if nome in ("erro", "vinheta"):
            try:
                self.root.bell()
            except tk.TclError:
                pass

    def alternar_som(self):
        self.som_ligado = not self.som_ligado
        self._volume_musica(VOLUME_MUSICA)
        self._atualizar_botao_som()

    def _tocar_vinheta(self):
        """Vinheta 8-bit original ao concluir a senha; a trilha abaixa enquanto ela toca."""
        self._volume_musica(VOLUME_MUSICA_ABAFADA)
        self.root.after(2800, lambda: self._volume_musica(VOLUME_MUSICA))
        self._tocar("vinheta")

    # -----------------------------------------------------------------------
    # LOGICA DA SENHA
    # -----------------------------------------------------------------------

    def _receber_gesto(self, gesto, movimento, margem):
        agora = self.relogio()
        self.total_recebido += 1
        self.ultimo_gesto = gesto
        self.ultimo_movimento = movimento
        self.margem = margem
        self.guia.resultado(gesto, movimento and gesto != CLASSE_NEUTRA, agora)

        if self.estado in ("sucesso", "negado"):      # tela de resultado: ignora gestos
            self._desenhar()
            return

        # "nenhum" / sem movimento: nao conta como letra
        if gesto == CLASSE_NEUTRA or not movimento:
            self.aguardando_rearme = False
            if movimento:                              # mexeu a mao, mas nao parece um gesto
                self.mensagem = "Não reconheci esse movimento. Tente de novo!"
                self.cor_mensagem = CORES["amarelo_escuro"]
            self._desenhar()
            return

        # (opcional) modo antigo: exige um "nenhum" entre dois gestos
        if self.rearme_nenhum and self.aguardando_rearme:
            self.mensagem = "Aguardando o sistema liberar o próximo gesto..."
            self.cor_mensagem = CORES["texto"]
            self._desenhar()
            return

        if agora - self.t_ultimo_gesto < INTERVALO_MIN_GESTOS_S:
            return                                      # linha G repetida logo em seguida

        if margem < self.margem_min:
            self.mensagem = f"Gesto incerto (margem {margem}). Repita!"
            self.cor_mensagem = CORES["amarelo_escuro"]
            self._tocar("erro")
            self._desenhar()
            return

        self.t_ultimo_gesto = agora
        self.aguardando_rearme = self.rearme_nenhum
        self._registrar_gesto(gesto)

    def _registrar_gesto(self, gesto):
        posicao = len(self.sequencia)
        if posicao >= len(SENHA):
            return
        self.sequencia.append(gesto)
        self._tocar("bip")
        n = len(self.sequencia)

        if n < len(SENHA):
            if self.dica:
                certo = gesto == SENHA[posicao]
                self.mensagem = (f"✓ Certo! Gesto {n} de {len(SENHA)}: {gesto}." if certo
                                 else f"✗ Errado: esperado {SENHA[posicao]}, lido {gesto}.")
                self.cor_mensagem = CORES["verde_escuro"] if certo else CORES["erro"]
            else:
                self.mensagem = f"Gesto {n} de {len(SENHA)} lido: {gesto}. Faça o próximo!"
                self.cor_mensagem = CORES["texto"]
            self._desenhar()
        else:
            self._julgar()

    def _julgar(self):
        """Com os 3 gestos lidos, diz se a senha esta certa ou errada."""
        if self.sequencia == SENHA:
            self._desbloquear()
            return
        self.estado = "negado"
        self.mensagem = "Senha incorreta. A porta continua trancada."
        self.cor_mensagem = CORES["erro"]
        self._tocar("erro")
        self._id_reinicio = self.root.after(int(TEMPO_NEGADO_S * 1000), self.reiniciar)
        self._desenhar()

    def _desbloquear(self):
        self.estado = "sucesso"
        self.mensagem = "MOEDA EXTRA! A fechadura foi desbloqueada!"
        self.cor_mensagem = CORES["verde_escuro"]
        self._desenhar()
        self._tocar_vinheta()
        self._id_reinicio = self.root.after(int(TEMPO_SUCESSO_S * 1000), self.reiniciar)

        if self.demo:
            self.status = "DEMO: aqui o ESP32 receberia o comando B."
            self._atualizar_status()
        else:
            self._enviar_comando_buzzer()

    def _enviar_comando_buzzer(self):
        # Contrato com o firmware: receber a linha "B" deve acionar o buzzer.
        ser = self.serial_obj
        if ser is None or not ser.is_open:
            self.status = "Senha correta, mas sem conexão para acionar o buzzer."
            self._atualizar_status()
            return

        try:
            ser.write(b"B\n")
            ser.flush()
            self.status = "Senha correta! Comando B enviado ao ESP32."
        except Exception as erro:
            self.status = f"Desbloqueado na tela; falha ao enviar comando: {erro}"

        self._atualizar_status()

    def reiniciar(self):
        if self._id_reinicio is not None:           # cancela reinicio agendado anterior
            try:
                self.root.after_cancel(self._id_reinicio)
            except Exception:
                pass
            self._id_reinicio = None
        self.sequencia.clear()
        self.aguardando_rearme = False
        self.estado = "aguardando"
        self.mensagem = "Senha reiniciada. Faça o primeiro gesto!"
        self.cor_mensagem = CORES["texto"]
        self._desenhar()

    # -----------------------------------------------------------------------
    # MODO DEMONSTRACAO: simula as linhas D (sensores) e a linha G (resultado)
    # -----------------------------------------------------------------------

    def simular_gesto(self, gesto):
        """Comeca um gesto simulado: mao se mexe, para, e o 'ESP32' responde com a linha G."""
        if self._sim is not None or gesto not in DEMO_DURACAO_S:
            return
        self._sim = {
            "gesto": gesto, "k": 0, "fim": None,
            "n_mov": int(DEMO_DURACAO_S[gesto] * 1000 / PERIODO_MS),
            "f1": random.choice((1.0, 1.5)), "f2": 1.0,
            "p1": random.uniform(0, 1.0),
        }

    def _tick_demo(self):
        if self.fechado:
            return
        self._demo_t += PERIODO_MS
        ruido = lambda: random.uniform(-0.25, 0.25)
        sim = self._sim
        if sim is None:
            d1, d2 = 11 + ruido(), 12 + ruido()
        else:
            k = sim["k"]
            sim["k"] += 1
            if k < sim["n_mov"]:
                fase = 2 * math.pi * k / sim["n_mov"]
                d1 = 11 + 6 * math.sin(fase * sim["f1"] + sim["p1"]) + ruido()
                d2 = 11 + 6 * math.cos(fase * sim["f2"]) + ruido()
                sim["fim"] = (d1, d2)
            else:
                d1, d2 = sim["fim"][0] + ruido() * 0.4, sim["fim"][1] + ruido() * 0.4
            if k >= sim["n_mov"] + DEMO_QUIETO_LEITURAS:
                self._sim = None
                self._receber_gesto(sim["gesto"], True, random.randint(3000, 15000))
        self.guia.alimentar(self._demo_t, d1, d2, self.relogio())
        self.root.after(PERIODO_MS, self._tick_demo)

    def fechar(self):
        if self.fechado:
            return
        self.fechado = True
        self.parar.set()
        try:
            if self.audio_disponivel:
                pygame.mixer.stop()
                pygame.mixer.music.stop()
        except Exception:
            pass
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(
        description="Interface Mario-core para fechadura gestual"
    )
    parser.add_argument("--porta", default=PORTA_PADRAO)
    parser.add_argument("--baud", type=int, default=BAUD_PADRAO)
    parser.add_argument(
        "--demo", action="store_true",
        help="abre a interface sem ESP32 (teclas O, L, I simulam gestos; X = movimento "
             "nao reconhecido; N = nenhum)"
    )
    parser.add_argument(
        "--margem-min", type=int, default=MARGEM_MIN_PADRAO,
        help="rejeita gestos com margem menor que isso (0 = aceita todos)"
    )
    parser.add_argument(
        "--dica", action="store_true",
        help="modo treino: diz na hora se cada gesto esta certo ou errado"
    )
    parser.add_argument(
        "--ocultar-senha", action="store_true",
        help="mostra '?' nos indicadores em vez das letras da senha"
    )
    parser.add_argument(
        "--rearme-nenhum", action="store_true",
        help="exige uma leitura 'nenhum' entre dois gestos (comportamento antigo)"
    )
    parser.add_argument(
        "--musica", default=None,
        help="arquivo de musica seu (ogg/wav/mp3) no lugar da trilha sintetizada"
    )
    parser.add_argument("--sem-musica", action="store_true", help="comeca com o som desligado")
    args = parser.parse_args()

    if not args.demo and serial is None:
        raise SystemExit(
            "pyserial não está instalado. Execute: pip install pyserial"
        )

    root = tk.Tk()
    app = FechaduraMario(
        root, args.porta, args.baud, args.demo,
        margem_min=args.margem_min, dica=args.dica, ocultar_senha=args.ocultar_senha,
        rearme_nenhum=args.rearme_nenhum, musica=args.musica, sem_musica=args.sem_musica,
    )
    root.bind("m", lambda _e: app.alternar_som())

    if args.demo:
        root.bind("o", lambda _e: app.simular_gesto("O"))
        root.bind("l", lambda _e: app.simular_gesto("L"))
        root.bind("i", lambda _e: app.simular_gesto("I"))
        root.bind("x", lambda _e: app._receber_gesto("nenhum", True, 0))
        root.bind("n", lambda _e: app._receber_gesto("nenhum", False, 0))
        app.mensagem = "DEMO: pressione O, L, I no teclado (M liga/desliga o som)."
        app._desenhar()

    root.mainloop()


if __name__ == "__main__":
    main()