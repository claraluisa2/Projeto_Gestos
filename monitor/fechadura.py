#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Fechadura gestual - interface Mario-core
Aplicacao separada do monitor_gestos.py. Nao altera nem substitui o monitor.

Protocolo recebido do ESP32:
    D,tempo_ms,d1,d2
    G,gesto,movimento,margem

Protocolo enviado ao ESP32 quando a senha esta correta:
    B

O firmware do ESP32 devera ler a linha "B" e acionar o buzzer.
"""

import argparse
import random
import threading
import time
import tkinter as tk
import math
from array import array
from tkinter import messagebox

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


class FechaduraMario:
    def __init__(self, root, porta, baud, demo=False):
        self.root = root
        self.porta = porta
        self.baud = baud
        self.demo = demo

        self.parar = threading.Event()
        self.fila_eventos = []
        self.lock_fila = threading.Lock()
        self.serial_obj = None

        self.sequencia = []
        self.aguardando_rearme = False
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
        if pygame is not None:
            try:
                pygame.mixer.init(frequency=22050, size=-16, channels=1)
                self.audio_disponivel = True
            except Exception:
                self.audio_disponivel = False

        self._montar_janela()
        self._desenhar()

        if self.demo:
            self.status = "MODO DEMONSTRAÇÃO — gestos simulados"
            self._atualizar_status()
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

    def _desenhar(self):
        if not hasattr(self, "canvas"):
            return

        c = self.canvas
        c.delete("all")
        largura = max(c.winfo_width(), 600)
        altura = max(c.winfo_height(), 420)
        self._desenhar_cenario(largura, altura)

        c.create_text(
            largura / 2, 32, text="FASE 1-1: A PORTA SECRETA",
            fill=CORES["azul_escuro"],
            font=("DejaVu Sans", 15, "bold")
        )

        # Cartao principal
        cx = largura / 2
        cy = altura * 0.47
        c.create_rectangle(
            cx - 285, cy - 165, cx + 285, cy + 178,
            fill=CORES["creme"], outline=CORES["azul_escuro"], width=5
        )

        aberto = self.estado == "sucesso"
        self._desenhar_cadeado(cx, cy - 36, aberto=aberto)

        if aberto:
            titulo = "FASE CONCLUÍDA!"
            subtitulo = "Você desbloqueou a porta!"
        elif self.estado == "erro":
            titulo = "OPS! TENTE DE NOVO"
            subtitulo = "A sequência não corresponde."
        else:
            titulo = "ENCONTRE A SEQUÊNCIA"
            subtitulo = "Faça os gestos na ordem correta."

        c.create_text(
            cx, cy + 93, text=titulo, fill=CORES["azul_escuro"],
            font=("DejaVu Sans", 17, "bold")
        )
        c.create_text(
            cx, cy + 120, text=subtitulo, fill=CORES["texto"],
            font=("DejaVu Sans", 10)
        )

        # Indicadores O, L, I
        inicio = cx - 105
        for i, letra in enumerate(SENHA):
            x = inicio + i * 105
            preenchido = i < len(self.sequencia) or aberto
            cor = CORES["verde"] if preenchido else CORES["branco"]
            c.create_rectangle(
                x - 34, cy + 143, x + 34, cy + 197,
                fill=cor, outline=CORES["azul_escuro"], width=3
            )
            c.create_text(
                x, cy + 170, text=letra,
                fill=CORES["branco"] if preenchido else CORES["azul_escuro"],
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
        c.create_text(
            cx, altura - 66,
            text=f"Último reconhecimento: {gesto_texto}",
            fill=CORES["azul_escuro"],
            font=("DejaVu Sans", 9)
        )

    def _atualizar_status(self):
        if hasattr(self, "status_label"):
            modo = "DEMO" if self.demo else self.status
            self.status_label.configure(text=modo)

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
            elif evento[0] == "gesto":
                self._receber_gesto(evento[1], evento[2], evento[3])

        if not self.fechado:
            self.root.after(80, self._processar_fila)

    def _tocar_vinheta(self):
        """Toca uma vinheta 8-bit original ao concluir a senha."""
        if not self.audio_disponivel:
            # Feedback mínimo caso pygame/áudio não esteja disponível.
            try:
                self.root.bell()
            except tk.TclError:
                pass
            return

        # Melodia original curta, em estilo de videogame retrô.
        notas = [659, 784, 988, 1319, 1047, 1319]
        duracao_nota = 0.115
        taxa = 22050
        amostras = array("h")

        for frequencia in notas:
            quantidade = int(taxa * duracao_nota)
            for i in range(quantidade):
                t = i / taxa
                envelope = min(1.0, i / 180, (quantidade - i) / 350)
                # Onda quadrada para um timbre simples de 8 bits.
                valor = 1.0 if math.sin(2 * math.pi * frequencia * t) >= 0 else -1.0
                amostras.append(int(10500 * valor * max(0.0, envelope)))

            # Pequena pausa entre as notas.
            amostras.extend(array("h", [0] * int(taxa * 0.025)))

        try:
            som = pygame.mixer.Sound(buffer=amostras.tobytes())
            som.play()
        except Exception:
            try:
                self.root.bell()
            except tk.TclError:
                pass

    # -----------------------------------------------------------------------
    # LOGICA DA SENHA
    # -----------------------------------------------------------------------

    def _receber_gesto(self, gesto, movimento, margem):
        self.total_recebido += 1
        self.ultimo_gesto = gesto
        self.ultimo_movimento = movimento
        self.margem = margem

        # "nenhum" ou movimento=False rearma a leitura para o proximo gesto.
        # Isso evita contar varias janelas consecutivas como varias letras.
        if gesto == CLASSE_NEUTRA or not movimento:
            self.aguardando_rearme = False
            if self.estado not in ("sucesso", "erro"):
                self.mensagem = "Movimento liberado. Pode fazer o próximo gesto!"
                self.cor_mensagem = CORES["texto"]
            self._desenhar()
            return

        if self.estado in ("sucesso", "erro"):
            return

        if not movimento or gesto == CLASSE_NEUTRA:
            return

        if self.aguardando_rearme:
            return

        self.aguardando_rearme = True
        self._validar_letra(gesto)

    def _validar_letra(self, gesto):
        posicao = len(self.sequencia)

        if posicao >= len(SENHA):
            return

        esperado = SENHA[posicao]

        if gesto == esperado:
            self.sequencia.append(gesto)
            self.estado = "aguardando"
            self.mensagem = f"Boa! {len(self.sequencia)} de {len(SENHA)} gestos."
            self.cor_mensagem = CORES["verde_escuro"]

            if self.sequencia == SENHA:
                self._desbloquear()
        else:
            self.estado = "erro"
            self.mensagem = f"Era {esperado}, mas foi reconhecido {gesto}. Tente novamente!"
            self.cor_mensagem = CORES["erro"]
            self.root.after(1300, self.reiniciar)

        self._desenhar()

    def _desbloquear(self):
        self.estado = "sucesso"
        self.mensagem = "MOEDA EXTRA! A fechadura foi desbloqueada!"
        self.cor_mensagem = CORES["verde_escuro"]
        self._desenhar()
        self._tocar_vinheta()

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
        self.sequencia.clear()
        self.aguardando_rearme = False
        self.estado = "aguardando"
        self.mensagem = "Senha reiniciada. Faça o primeiro gesto!"
        self.cor_mensagem = CORES["texto"]
        self._desenhar()

    # -----------------------------------------------------------------------
    # MODO DEMONSTRACAO
    # -----------------------------------------------------------------------

    def simular_gesto(self, gesto):
        """Injeta um resultado de classificacao para testar a interface."""
        self._receber_gesto(gesto, True, random.randint(10, 100))

    def fechar(self):
        if self.fechado:
            return
        self.fechado = True
        self.parar.set()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(
        description="Interface Mario-core para fechadura gestual"
    )
    parser.add_argument("--porta", default=PORTA_PADRAO)
    parser.add_argument("--baud", type=int, default=BAUD_PADRAO)
    parser.add_argument(
        "--demo", action="store_true",
        help="abre a interface sem ESP32 (atalhos O, L, I para simular)"
    )
    args = parser.parse_args()

    if not args.demo and serial is None:
        raise SystemExit(
            "pyserial não está instalado. Execute: pip install pyserial"
        )

    root = tk.Tk()
    app = FechaduraMario(root, args.porta, args.baud, args.demo)

    if args.demo:
        root.bind("o", lambda _e: app.simular_gesto("O"))
        root.bind("l", lambda _e: app.simular_gesto("L"))
        root.bind("i", lambda _e: app.simular_gesto("I"))
        root.bind("n", lambda _e: app._receber_gesto("nenhum", False, 0))
        app.mensagem = "DEMO: pressione O, N, L, N, I no teclado."
        app._desenhar()

    root.mainloop()


if __name__ == "__main__":
    main()
