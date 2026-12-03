# Plataforma Preditiva de Rotas — Navegação Segura ABC

Aplicativo de navegação e roteamento inteligente (PWA) focado no **Grande ABC Paulista**, projetado para **detectar e contornar áreas de alagamento e enchentes** em tempo real.

> 📄 **Relatório Acadêmico:** O relatório técnico completo elaborado para avaliação universitária (organização de tarefas, tecnologias, diagramas de arquitetura, trechos de código comentados, procedimentos de teste e custos) encontra-se em [**documentacao/RELATORIO_TECNICO.md**](documentacao/RELATORIO_TECNICO.md).

---

## 🚀 Funcionalidades

- **Prevenção Ativa de Alagamentos em Tempo Real:**
  - **Regiões Vulneráveis + CEMADEN (`zonas_risco`):** As regiões historicamente vulneráveis ficam cadastradas no banco e têm seu `status` alternado automaticamente pelo `alert_service` entre `'normal'` (ocultas no mapa) e `'alerta'` (exibidas em vermelho no mapa com raio de 150m) conforme o volume de chuva nas estações próximas.
  - **Alertas Comunitários Imediatos (`community_reports`):** Relatos enviados pelos usuários (com foto comprimida automaticamente em **WebP** no navegador) entram no mapa **imediatamente ao serem denunciados**, têm validade automática de 4 horas (`validade_ate`) e também desviam rotas automaticamente.
  - **Recálculo Ao Vivo em Andamento:** Sincronização contínua via **Supabase Realtime (WebSocket) + Polling a cada 20s**. Se um novo alerta surgir no caminho de quem já está dirigindo, o app avisa na tela e recalcula a rota segura a partir do GPS atual sem precisar recarregar a página.
- **Proteção Fail-Fast de Ambiente:** Bloqueia preventivamente a compilação (`next build`) e a execução (`next dev` / `next start`) caso `SUPABASE_SERVICE_ROLE_KEY` não esteja configurada, evitando falhas internas `HTTP 500`.
- **Múltiplos Modos de Transporte:** Perfis dedicados para **Carro**, **A pé**, **Bicicleta** e **Transporte Público** (rota multimodal simulada com caminhada, ônibus e trem/metrô).
- **Busca Rápida e Localizada:** Autocomplete via Photon com delimitação geográfica (Bounding Box) restrita ao ABC.
- **Navegação GPS em Tempo Real:**
  - *Snap-to-Route:* Estabiliza o cursor sobre a via, eliminando oscilações do GPS.
  - *Filtro de Ruído:* Ignora variações menores que 3m ou giros abaixo de 10°.
  - *Instruções em PT-BR:* Reconhece o gênero da via ("na Rua", "no Viaduto", "pela Avenida").
  - *Detecção de Desvio:* Alerta quando o usuário sai da rota (>60m) com recálculo em um clique.
- **Câmera Imersiva (Visão 3D):** Alternância entre visão superior (2D) e perspectiva 3D (*heading-up*, inclinada a 55°, acompanhando o deslocamento).
- **PWA e Screen WakeLock:** Instalável no celular (Android/iOS) como app nativo e mantém a tela acesa durante o trajeto.

---

## 🧠 Como Funciona a Lógica de Desvio

```mermaid
flowchart TD
    A[Origem e Destino] --> B[OSRM calcula até 3 alternativas]
    B --> C{Cruza zona de risco? (raio 150m)}
    C -->|Não| D[Rota Segura aprovada]
    C -->|Sim| E[Aplica Waypoint de Fuga e recalcula]
    E --> F{Desvio contornou a água?}
    F -->|Sim| G[Rota aprovada com etiqueta 'Com desvio']
    F -->|Não| H[Rota descartada]
    D --> I[Condutor escolhe a melhor rota]
    G --> I
    H --> J{Todas bloqueadas?}
    J -->|Sim| K[ALERTA VERMELHO: Área sem desvios seguros]
```

1. **Duas Fontes Dinâmicas no Supabase:**
   - **`zonas_risco` (Monitoramento Climático CEMADEN):** Guarda a lista permanente de regiões vulneráveis. O `alert_service` consulta os pluviômetros próximos e atualiza (`PATCH`) o campo `status` para `'alerta'` quando chove acima da tolerância e de volta para `'normal'` quando o clima estabiliza. O mapa exibe e evita apenas registros com `status = 'alerta'`.
   - **`community_reports` (Denúncias dos Usuários):** Gravados com `ativo = true` assim que enviados pelo botão **Reportar** (sem exigir aprovação prévia para aparecer no mapa), permanecendo ativos enquanto `validade_ate > agora`.
2. **Sincronização Contínua sem `F5`:** O mapa atualiza imediatamente após o envio de um relato, escuta eventos `INSERT`/`UPDATE`/`DELETE` via **Supabase Realtime** e mantém um *polling* periódico a cada 20s como *fallback*.
3. **Checagem Geométrica e Desvio Multidirecional:** Calcula a menor distância entre cada segmento da rota e todos os alertas ativos (oficiais e comunitários). Se houver colisão (< 150m), aplica vetores de fuga (`OFFSET_FUGA = 0.003` em múltiplos quadrantes) obrigando o OSRM a contornar a área afetada — inclusive recalculando automaticamente rotas de motoristas já em navegação.
4. **Alerta de Bloqueio:** Se nenhuma alternativa puder evitar os pontos ativos, a interface sinaliza bloqueio total da região.

---

## 🗄️ Esquema do Banco de Dados (Supabase)

O frontend sincroniza continuamente os alertas ativos através de `@supabase/supabase-js`:
```javascript
// 1. Regiões vulneráveis atualmente em estado de alerta climático
supabase.from('zonas_risco').select('*').eq('status', 'alerta');

// 2. Relatos comunitários ativos e dentro da janela de validade
supabase.from('community_reports')
  .select('id, lat, lng, tipo_incidente, descricao, created_at, validade_ate, status_moderacao')
  .eq('ativo', true)
  .or(`validade_ate.is.null,validade_ate.gt.${agoraIso}`);
```

### Tabela 1: `zonas_risco` (Regiões Vulneráveis Monitoradas pelo CEMADEN)

| Campo | Tipo | Obrigatório | Descrição | Exemplo |
|---|---|---|---|---|
| `id` | `int8` (PK) | Automático | Identificador único da região vulnerável | `2` |
| `latitude` | `float8` / `numeric` | **Sim** | Latitude decimal (WGS84) da região vulnerável | `-23.6335` |
| `longitude` | `float8` / `numeric` | **Sim** | Longitude decimal (WGS84) da região vulnerável | `-46.5598` |
| `status` | `text` | **Sim** | `'alerta'` (visível no mapa) ou `'normal'` (monitorando sem risco) | `'normal'` |
| `origem` | `text` | Não | Origem da última atualização (`'cemaden'`, `'manual'`) | `'cemaden'` |
| `created_at` | `timestamptz` | Automático | Data/hora de cadastro da região | `2026-11-26T22:29:08Z` |

### Tabela 2: `community_reports` (Relatos Imediatos de Usuários)

| Campo | Tipo | Obrigatório | Descrição | Exemplo |
|---|---|---|---|---|
| `id` | `uuid` (PK) | Automático | Identificador único do relato | `'681aaa1a-...'` |
| `lat` / `lng` | `float8` | **Sim** | Coordenadas geográficas da ocorrência reportada | `-23.6569` / `-46.5361` |
| `tipo_incidente` | `text` | **Sim** | Categoria reportada (`Alagamento`, `Via interditada`, etc.) | `'Alagamento'` |
| `descricao` | `text` | Não | Detalhes opcionais informados pelo cidadão | `'Água cobrindo a faixa'` |
| `foto_path` | `text` | Não | Caminho da foto comprimida em WebP no bucket privado | `'relatos/uuid.webp'` |
| `ativo` | `boolean` | **Sim** | `true` já no envio para exibição imediata no mapa | `true` |
| `status_moderacao`| `text` | Não | `'pendente'`, `'aprovado'` ou `'rejeitado'` | `'pendente'` |
| `validade_ate` | `timestamptz` | Não | Expiração automática do alerta (padrão: `+4 horas`) | `2026-12-03T04:00:00Z` |

---

## 🛠 Tecnologias

- **Frontend:** Next.js 16 (App Router, Turbopack, React 19)
- **Mapas:** Leaflet + Leaflet Routing Machine
- **Roteamento:** OSRM (Open Source Routing Machine)
- **Geocodificação:** Komoot Photon API (OSM)
- **Banco de Dados:** Supabase
- **Serviço de Alertas:** Python 3 (autônomo, sem dependências externas)
- **PWA:** `@ducanh2912/next-pwa`
- **Estilo:** Tailwind CSS 4 + Glassmorphism personalizado

---

## 📂 Estrutura de Arquivos

```text
plataforma-preditiva-rotas/
├── alert_service/         # SERVIÇO DE MONITORAMENTO E ALERTAS (Python)
│   ├── .env.example       # Modelo de variáveis de ambiente (CEMADEN, Supabase)
│   ├── alert.py           # Motor espacial (3km) e transição de status ('alerta'/'normal')
│   └── main.py            # Ponto de entrada do serviço
├── app/
│   ├── api/reportes/      # APIs de envio de relatos comunitários e votação
│   ├── layout.tsx         # Metadados PWA, fontes e tema
│   ├── page.tsx           # Ponto de entrada (carrega MapaABC via dynamic import)
│   ├── MapaABC.js         # Núcleo: mapa, Realtime/polling, GPS, câmera 3D e desvios
│   ├── supabase.js        # Cliente público de conexão com o Supabase
│   └── globals.css        # Estilos globais
├── components/
│   ├── BotaoReporte.jsx       # Formulário flutuante de denúncia comunitária
│   └── InterfaceEnchentes.tsx # Componente complementar de alertas da Defesa Civil
├── src/lib/supabase/
│   ├── admin.js           # Cliente administrativo (service_role) para rotas de escrita
│   └── validateEnv.ts     # Validador fail-fast que impede build/dev sem chaves
├── utils/
│   └── imageCompressor.js # Compressor de fotos para WebP no navegador antes do upload
├── documentacao/          # DADOS HISTÓRICOS, PLUVIÔMETROS E RELATÓRIO TÉCNICO
├── instrumentation.ts     # Validação de ambiente no startup do servidor Next.js
├── .env.example           # Modelo de variáveis de ambiente da aplicação web
└── public/
    ├── manifest.json      # Configuração PWA para instalação mobile
    └── icon.png           # Ícone do aplicativo
```

---

## 🏁 Como Executar

### 1. Aplicação Web (Next.js)

Antes de iniciar ou compilar o servidor, copie `.env.example` para `.env.local` e preencha `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY` e **obrigatoriamente** `SUPABASE_SERVICE_ROLE_KEY` (sem ela o servidor aborta na largada com alerta explicativo para evitar erros `HTTP 500`):

```bash
cp .env.example .env.local
```

#### Com Bun
```bash
bun install
bun run dev
```

#### Com Node / NPM
```bash
npm install
npm run dev
```

#### Acesso no Smartphone (Rede Local)
```bash
bun run dev -- -H 0.0.0.0
```
Acesse pelo navegador do celular: `http://<SEU-IP-LOCAL>:3000`.

---

### 2. Serviço de Alertas (alert_service)

Serviço em Python para monitorar as estações do CEMADEN, disparar alertas de alagamento para o Supabase e gerar relatórios visuais em PDF (`alert_service/relatorio_alertas.pdf`).

#### 2.1. Instalação e Configuração
```bash
cd alert_service

# Copiar arquivo de variáveis de ambiente
cp .env.example .env

# Instalar dependências com Poetry (Recomendado)
poetry install

# Ou com pip nativo:
pip install -r requirements.txt
```

#### 2.2. Comandos de Execução

| Objetivo | Comando com Poetry | Comando com Python Nativo |
|---|---|---|
| **Loop Contínuo (Padrão a cada 10 min)** | `poetry run python main.py` | `py main.py` |
| **Rodada Única de Teste (`--once`)** | `poetry run python main.py --once` | `py main.py --once` |
| **Simulação de Chuva e Alertas (`--simular`)** | `poetry run python main.py --once --simular` | `py main.py --once --simular` |
| **Alterar Intervalo (ex: a cada 5 min)** | `poetry run python main.py --intervalo 5` | `py main.py --intervalo 5` |
| **Alterar Raio de Influência (ex: 5 km)** | `poetry run python main.py --once --raio 5.0` | `py main.py --once --raio 5.0` |
| **Forçar Modo Mock no Supabase** | `poetry run python main.py --once --mock-supabase` | `py main.py --once --mock-supabase` |
| **Caminho Personalizado do PDF** | `poetry run python main.py --once --pdf-path relatorio.pdf` | `py main.py --once --pdf-path relatorio.pdf` |
| **Executar Sem Gerar PDF** | `poetry run python main.py --once --sem-pdf` | `py main.py --once --sem-pdf` |
| **Testar Alerta Real com Limiar Reduzido (`1 mm`)** | `poetry run python main.py --once --sem-pdf --tolerancia 1.0` | `py main.py --once --sem-pdf --tolerancia 1.0` |
| **Executar com `.env` Customizado** | `poetry run python main.py --env-file .env.prod` | `py main.py --env-file .env.prod` |

---

### 3. Monitoramento 24/7 no GitHub Actions & Teste de 1 mm

O serviço `alert_service` roda automaticamente na nuvem pelo workflow [`.github/workflows/monitor-cemaden.yml`](.github/workflows/monitor-cemaden.yml):
* **Agendamento contínuo (`schedule`):** executa `python alert_service/main.py --once --sem-pdf` automaticamente **a cada 15 minutos** (`*/15 * * * *`), sem custos de servidor em repositórios públicos.
* **Auto-seed das 16 regiões:** na primeira execução após rodar [`alert_service/seed.sql`](alert_service/seed.sql) no SQL Editor do Supabase, o script cadastra automaticamente todas as 16 regiões de [`documentacao/vulnerabilidade_alagamentos_santo_andre.csv`](documentacao/vulnerabilidade_alagamentos_santo_andre.csv) (incluindo os 9 polos extraídos da base oficial da Defesa Civil `2025_inundacoes.json`) com `status='normal'`.
* **Secrets obrigatórios no GitHub (`Settings → Secrets and variables → Actions`):** `CEMADEN_EMAIL`, `CEMADEN_PASSWORD`, `SUPABASE_URL` e `SUPABASE_SERVICE_ROLE_KEY`.
* **Teste controlado com `1 mm` de chuva (`--tolerancia 1.0`):**
  * Como em dias sem tempestade os pontos reais exigem `15 mm`, `20 mm` ou `25 mm` para acionar alerta, foi criada a flag opcional `--tolerancia <mm>` (também disponível como campo **`tolerancia`** ao clicar em **Actions → Monitoramento CEMADEN -> Supabase → Run workflow**).
  * Ela sobrescreve **apenas em memória** o limiar de todos os pontos (ex.: `1.0`), preservando intacto o arquivo CSV. Qualquer garoa real captada pelo CEMADEN acima de `1 mm` aciona `status='alerta'` no Supabase e acende os círculos vermelhos ao vivo no mapa via Realtime.
  * Para encerrar o teste e normalizar todas as regiões de volta para `status='normal'`, basta rodar novamente o workflow (ou `py main.py --once --sem-pdf`) com o campo `tolerancia` vazio.

---

### 4. Deploy do Aplicativo Web na Vercel

1. Acesse [vercel.com](https://vercel.com), entre com sua conta do GitHub e clique em **Add New → Project**.
2. Importe o repositório `plataforma-preditiva-rotas` (o framework **Next.js** é detectado automaticamente).
3. Em **Environment Variables**, cadastre as 3 variáveis obrigatórias (Production / Preview):
   * `NEXT_PUBLIC_SUPABASE_URL` = URL do seu projeto Supabase
   * `NEXT_PUBLIC_SUPABASE_ANON_KEY` = chave pública (`sb_publishable_...`)
   * `SUPABASE_SERVICE_ROLE_KEY` = chave privada (`sb_secret_...`)
4. Clique em **Deploy**. A Vercel gera automaticamente uma URL **HTTPS**, liberando a geolocalização/GPS real nos celulares.

*Para mais detalhes dos parâmetros e estrutura do serviço, consulte o [README do alert_service](alert_service/README.md).*

