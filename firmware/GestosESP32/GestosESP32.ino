#include <Arduino.h>
#include <math.h>
#include <string.h>
#include "extrator_features.h"
#include "gestos_nn.h"

// ============================================================
// SENSORES HC-SR04
// ============================================================

#define TRIG1 5
#define ECHO1 18

#define TRIG2 6
#define ECHO2 7

#define DIST_MIN_CM 2.0f
#define DIST_MAX_CM 20.0f
#define TIMEOUT_US 4000UL
#define PERIODO_MS 70
#define INTERVALO_SENSORES_MS 30

// ============================================================
// LED RGB INTEGRADO (ESP32-S3 N16R8)
// ============================================================

// Na maioria das placas ESP32-S3 N16R8 fica no GPIO 48.
// Se nao piscar ao ligar, troque para 38.
#define LED_RGB_PIN 48

// Intensidade global de 0 a 255 (mantem a proporcao exata das cores)
#define LED_BRILHO 64

void definirLed(uint8_t r, uint8_t g, uint8_t b) {
    uint8_t rs = (uint16_t)r * LED_BRILHO / 255;
    uint8_t gs = (uint16_t)g * LED_BRILHO / 255;
    uint8_t bs = (uint16_t)b * LED_BRILHO / 255;

#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
    rgbLedWrite(LED_RGB_PIN, rs, gs, bs);
#else
    neopixelWrite(LED_RGB_PIN, rs, gs, bs);
#endif
}

void atualizarLedPorGesto(const char* gesto, bool movimento) {
    if (!movimento || gesto == nullptr) {
        definirLed(0, 0, 0);
        return;
    }

    if (strcmp(gesto, "O") == 0 || strcmp(gesto, "o") == 0) {
        definirLed(255, 0, 174);     // O -> #FF00AE (Magenta / Rosa)
    } else if (strcmp(gesto, "L") == 0 || strcmp(gesto, "l") == 0) {
        definirLed(7, 248, 216);     // L -> #07F8D8 (Ciano / Turquesa)
    } else if (strcmp(gesto, "I") == 0 || strcmp(gesto, "i") == 0) {
        definirLed(239, 232, 9);     // I -> #EFE809 (Amarelo)
    } else {
        definirLed(0, 0, 0);         // nenhum -> Apagado
    }
}

// ============================================================
// JANELA DE AQUISICAO
// ============================================================

#define JANELA_MS 3000

LeituraSensor buffer[EF_MAX_AMOSTRAS];
int nLeituras = 0;
uint32_t inicioJanela = 0;
bool janelaIniciada = false;

// ============================================================
// LEITURA DOS SENSORES
// ============================================================

float lerDistancia(int trigPin, int echoPin) {
    digitalWrite(trigPin, LOW);
    delayMicroseconds(2);
    digitalWrite(trigPin, HIGH);
    delayMicroseconds(10);
    digitalWrite(trigPin, LOW);

    unsigned long duracao = pulseIn(echoPin, HIGH, TIMEOUT_US);
    if (duracao == 0) {
        return -1;
    }

    float distancia = duracao / 58.0f;
    if (distancia < DIST_MIN_CM || distancia > DIST_MAX_CM) {
        return -1;
    }

    return distancia;
}

// ============================================================
// ENVIO DOS DADOS PARA O MONITOR PYTHON
// ============================================================

void enviarDados(float tempo, float d1, float d2) {
    Serial.print("D,");
    Serial.print(tempo, 0);
    Serial.print(",");
    Serial.print(d1, 2);
    Serial.print(",");
    Serial.println(d2, 2);
}

void enviarResultado(const char* gesto, bool movimento, int32_t margem) {
    Serial.print("G,");
    Serial.print(gesto);
    Serial.print(",");
    Serial.print(movimento ? 1 : 0);
    Serial.print(",");
    Serial.println(margem);
}

// ============================================================
// PROCESSAMENTO DA JANELA
// ============================================================

void processarJanela() {
    float features[EF_N_FEATURES];
    int8_t entrada[GNN_N_ENTRADA];
    int32_t margem = 0;
    bool movimento = false;

    bool sucesso = extrairFeatures(buffer, nLeituras, features, &movimento);
    if (!sucesso) {
        atualizarLedPorGesto("nenhum", false);
        enviarResultado("nenhum", false, 0);
        return;
    }

    for (int i = 0; i < GNN_N_ENTRADA; i++) {
        float valor = features[i] * GNN_ENTRADA_ESCALA;
        int32_t quantizado = (int32_t)floorf(valor + 0.5f);
        if (quantizado > 127) quantizado = 127;
        if (quantizado < -128) quantizado = -128;
        entrada[i] = (int8_t)quantizado;
    }

    int classe = gnn_classificar(entrada, &margem);
    const char* gesto = GNN_CLASSES[classe];

    atualizarLedPorGesto(gesto, movimento);
    enviarResultado(gesto, movimento, margem);
}

// ============================================================
// SETUP
// ============================================================

void setup() {
    Serial.begin(115200);

    pinMode(TRIG1, OUTPUT);
    pinMode(TRIG2, OUTPUT);
    pinMode(ECHO1, INPUT);
    pinMode(ECHO2, INPUT);

    digitalWrite(TRIG1, LOW);
    digitalWrite(TRIG2, LOW);

    // Teste visual das 3 cores dos gestos ao ligar a placa
    definirLed(255, 0, 174); delay(250); // O (#FF00AE)
    definirLed(7, 248, 216); delay(250); // L (#07F8D8)
    definirLed(239, 232, 9); delay(250); // I (#EFE809)
    definirLed(0, 0, 0);     delay(250); // Apaga e inicia

    Serial.println("ESP32-S3 - MONITOR DE GESTOS");
    Serial.println("Comunicacao serial iniciada.");
}

// ============================================================
// LOOP
// ============================================================

void loop() {
    static uint32_t proxima = millis();
    uint32_t t = millis();

    float d1 = lerDistancia(TRIG1, ECHO1);
    delay(INTERVALO_SENSORES_MS);
    float d2 = lerDistancia(TRIG2, ECHO2);

    if (!janelaIniciada) {
        inicioJanela = t;
        nLeituras = 0;
        janelaIniciada = true;
    }

    uint32_t tempoRelativo = t - inicioJanela;

    if (nLeituras < EF_MAX_AMOSTRAS) {
        buffer[nLeituras].tempo_ms = tempoRelativo;
        buffer[nLeituras].d1 = d1;
        buffer[nLeituras].d2 = d2;
        nLeituras++;
    }

    enviarDados(tempoRelativo, d1, d2);

    if (tempoRelativo >= JANELA_MS) {
        processarJanela();
        nLeituras = 0;
        janelaIniciada = false;
    }

    proxima += PERIODO_MS;
    int32_t resta = (int32_t)(proxima - millis());

    if (resta > 0) {
        delay(resta);
    } else {
        proxima = millis();
    }
}