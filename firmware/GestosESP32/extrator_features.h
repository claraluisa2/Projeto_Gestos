
#pragma once

#include <Arduino.h>
#include <math.h>

// ============================================================
// CONFIGURACOES IGUAIS AO PYTHON
// ============================================================

#define EF_N_PONTOS       16
#define EF_N_FEATURES     38
#define EF_MAX_AMOSTRAS   48

#define EF_ESCALA_CM      50.0
#define EF_JANELA_S       3.0
#define EF_JANELA_MOV     8
#define EF_DESLOC_MIN_CM  3.0
#define EF_EPS_LIMIAR     0.0001
#define EF_MARGEM         1
#define EF_MIN_AMOSTRAS   8
#define EF_FRACAO_VALIDA  0.70
#define EF_EPS_DESC       0.001

// Uma leitura completa dos dois sensores
struct LeituraSensor {
    uint32_t tempo_ms;
    float d1;
    float d2;
};

// ============================================================
// MEDIANA DE TRES VALORES
// ============================================================

static double mediana3Valores(double a, double b, double c) {
    if (a > b) {
        double temp = a;
        a = b;
        b = temp;
    }

    if (b > c) {
        double temp = b;
        b = c;
        c = temp;
    }

    if (a > b) {
        double temp = a;
        a = b;
        b = temp;
    }

    return b;
}

static void aplicarMediana3(
    const double entrada[],
    double saida[],
    int n
) {
    for (int i = 0; i < n; i++) {
        double a = entrada[(i > 0) ? i - 1 : 0];
        double b = entrada[i];
        double c = entrada[(i < n - 1) ? i + 1 : n - 1];

        saida[i] = mediana3Valores(a, b, c);
    }
}

// ============================================================
// INTERPOLACAO DAS LEITURAS INVALIDAS
// ============================================================

static bool limparLeituras(
    const LeituraSensor dados[],
    int n,
    double x[],
    double y[]
) {
    int validasX = 0;
    int validasY = 0;

    for (int i = 0; i < n; i++) {
        x[i] = dados[i].d1;
        y[i] = dados[i].d2;

        if (x[i] > 0) validasX++;
        if (y[i] > 0) validasY++;
    }

    if ((double)validasX / n < EF_FRACAO_VALIDA ||
        (double)validasY / n < EF_FRACAO_VALIDA) {
        return false;
    }

    // Interpola os valores invalidos de cada sensor
    for (int eixo = 0; eixo < 2; eixo++) {

        double *v = (eixo == 0) ? x : y;

        for (int i = 0; i < n; i++) {

            if (v[i] > 0) continue;

            int anterior = i - 1;
            int posterior = i + 1;

            while (anterior >= 0 && v[anterior] <= 0) {
                anterior--;
            }

            while (posterior < n && v[posterior] <= 0) {
                posterior++;
            }

            if (anterior < 0) {
                v[i] = v[posterior];
            }
            else if (posterior >= n) {
                v[i] = v[anterior];
            }
            else {
                double t0 = dados[anterior].tempo_ms;
                double t1 = dados[posterior].tempo_ms;
                double ti = dados[i].tempo_ms;

                double proporcao = (ti - t0) / (t1 - t0);

                v[i] = v[anterior] +
                       proporcao * (v[posterior] - v[anterior]);
            }
        }
    }

    return true;
}

// ============================================================
// DETECCAO DO TRECHO COM MOVIMENTO
// ============================================================

static bool detectarMovimento(
    const double x[],
    const double y[],
    int n,
    int &i0,
    int &i1
) {
    double mx[EF_MAX_AMOSTRAS];
    double my[EF_MAX_AMOSTRAS];

    aplicarMediana3(x, mx, n);
    aplicarMediana3(y, my, n);

    if (n < EF_JANELA_MOV) {
        return false;
    }

    int primeiraAtiva = -1;
    int ultimaAtiva = -1;

    for (int i = 0; i <= n - EF_JANELA_MOV; i++) {

        double minX = mx[i];
        double maxX = mx[i];

        double minY = my[i];
        double maxY = my[i];

        for (int j = 1; j < EF_JANELA_MOV; j++) {

            if (mx[i + j] < minX) minX = mx[i + j];
            if (mx[i + j] > maxX) maxX = mx[i + j];

            if (my[i + j] < minY) minY = my[i + j];
            if (my[i + j] > maxY) maxY = my[i + j];
        }

        double deslocX = maxX - minX;
        double deslocY = maxY - minY;

        double desloc = (deslocX > deslocY)
                        ? deslocX : deslocY;

        if (desloc > EF_DESLOC_MIN_CM + EF_EPS_LIMIAR) {

            if (primeiraAtiva < 0) {
                primeiraAtiva = i;
            }

            ultimaAtiva = i;
        }
    }

    // Sem movimento: mantem a janela inteira.
    // Isso permite representar a classe "nenhum".
    if (primeiraAtiva < 0) {
        i0 = 0;
        i1 = n;
        return false;
    }

    i0 = primeiraAtiva - EF_MARGEM;

    if (i0 < 0) {
        i0 = 0;
    }

    i1 = ultimaAtiva + EF_JANELA_MOV + EF_MARGEM;

    if (i1 > n) {
        i1 = n;
    }

    return true;
}

// ============================================================
// INTERPOLACAO TEMPORAL
// ============================================================

static double interpolarTempo(
    const double tempos[],
    const double valores[],
    int n,
    double alvo
) {
    if (alvo <= tempos[0]) {
        return valores[0];
    }

    if (alvo >= tempos[n - 1]) {
        return valores[n - 1];
    }

    int i = 0;

    while (i < n - 1 && tempos[i + 1] < alvo) {
        i++;
    }

    double proporcao =
        (alvo - tempos[i]) / (tempos[i + 1] - tempos[i]);

    return valores[i] +
           proporcao * (valores[i + 1] - valores[i]);
}

// ============================================================
// EXTRACAO DAS 38 CARACTERISTICAS
// ============================================================

static bool extrairFeatures(
    const LeituraSensor dados[],
    int n,
    float features[EF_N_FEATURES],
    bool *movimentoDetectado = nullptr
) {
    if (n < EF_MIN_AMOSTRAS || n > EF_MAX_AMOSTRAS) {
        return false;
    }

    double x[EF_MAX_AMOSTRAS];
    double y[EF_MAX_AMOSTRAS];

    // 1. Limpeza e interpolacao
    if (!limparLeituras(dados, n, x, y)) {
        return false;
    }

    // 2. Detectar e recortar movimento
    int i0 = 0;
    int i1 = n;

    bool movimento = detectarMovimento(x, y, n, i0, i1);

    if (movimentoDetectado != nullptr) {
        *movimentoDetectado = movimento;
    }

    int quantidade = i1 - i0;

    if (quantidade < EF_MIN_AMOSTRAS) {
        return false;
    }

    // 3. Criar tempos relativos ao inicio do trecho
    double tempos[EF_MAX_AMOSTRAS];
    double trechoX[EF_MAX_AMOSTRAS];
    double trechoY[EF_MAX_AMOSTRAS];

    double tempoInicial = dados[i0].tempo_ms;

    for (int i = 0; i < quantidade; i++) {

        int origem = i0 + i;

        tempos[i] =
            (double)dados[origem].tempo_ms - tempoInicial;

        trechoX[i] = x[origem];
        trechoY[i] = y[origem];
    }

    double duracaoMs = tempos[quantidade - 1];

    if (duracaoMs <= 0) {
        return false;
    }

    // 4. Reamostrar em 16 pontos igualmente espacados
    double ptsX[EF_N_PONTOS];
    double ptsY[EF_N_PONTOS];

    for (int i = 0; i < EF_N_PONTOS; i++) {

        double proporcao = (double)i / (EF_N_PONTOS - 1);

        double alvo = proporcao * duracaoMs;

        double px = interpolarTempo(
            tempos, trechoX, quantidade, alvo
        );

        double py = interpolarTempo(
            tempos, trechoY, quantidade, alvo
        );

        ptsX[i] = px / EF_ESCALA_CM;
        ptsY[i] = py / EF_ESCALA_CM;
    }

    // 5. Primeiras 32 caracteristicas: x0,y0,...,x15,y15
    int k = 0;

    for (int i = 0; i < EF_N_PONTOS; i++) {
        features[k++] = (float)ptsX[i];
        features[k++] = (float)ptsY[i];
    }

    // 6. Duracao normalizada
    double duracao = duracaoMs / 1000.0 / EF_JANELA_S;

    features[k++] = (float)duracao;

    // 7. Descritores geometricos
    double minX = ptsX[0];
    double maxX = ptsX[0];

    double minY = ptsY[0];
    double maxY = ptsY[0];

    double caminho = 0.0;
    double deslocamento = 0.0;
    double somaCruzada = 0.0;
    double somaProdutos = 0.0;

    double comp[EF_N_PONTOS - 1];
    double dx[EF_N_PONTOS - 1];
    double dy[EF_N_PONTOS - 1];

    for (int i = 0; i < EF_N_PONTOS; i++) {

        if (ptsX[i] < minX) minX = ptsX[i];
        if (ptsX[i] > maxX) maxX = ptsX[i];

        if (ptsY[i] < minY) minY = ptsY[i];
        if (ptsY[i] > maxY) maxY = ptsY[i];
    }

    for (int i = 0; i < EF_N_PONTOS - 1; i++) {

        dx[i] = ptsX[i + 1] - ptsX[i];
        dy[i] = ptsY[i + 1] - ptsY[i];

        comp[i] = sqrt(dx[i] * dx[i] + dy[i] * dy[i]);

        caminho += comp[i];
    }

    deslocamento = sqrt(
        pow(ptsX[EF_N_PONTOS - 1] - ptsX[0], 2) +
        pow(ptsY[EF_N_PONTOS - 1] - ptsY[0], 2)
    );

    for (int i = 0; i < EF_N_PONTOS - 2; i++) {

        somaCruzada +=
            dx[i] * dy[i + 1] -
            dy[i] * dx[i + 1];

        somaProdutos += comp[i] * comp[i + 1];
    }

    double largura = maxX - minX;
    double altura = maxY - minY;

    double fechamento =
        deslocamento / ((caminho > EF_EPS_DESC)
                        ? caminho : EF_EPS_DESC);

    double giro =
        somaCruzada / ((somaProdutos > EF_EPS_DESC)
                       ? somaProdutos : EF_EPS_DESC);

    features[k++] = (float)largura;
    features[k++] = (float)altura;
    features[k++] = (float)(caminho / 2.0);
    features[k++] = (float)fechamento;
    features[k++] = (float)giro;

    return (k == EF_N_FEATURES);
}
