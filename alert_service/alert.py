"""
Serviço de Monitoramento e Alertas de Alagamento (alert_service)
Santo André / Grande ABC Paulista
------------------------------------------------------------------
1. Carrega variáveis de ambiente automaticamente do arquivo .env.
2. Autentica no webservice do CEMADEN SGAA e renova o JWT automaticamente.
3. Lê as estações pluviométricas do CEMADEN.
4. Lê os pontos críticos e suas tolerâncias.
5. Mapeia a área de influência espacial entre pluviômetros e pontos vulneráveis.
6. Consulta periodicamente a API oficial do CEMADEN.
7. Insere alertas automáticos no Supabase com origem='cemaden'.
8. Preserva os pontos cadastrados manualmente.
9. Gera relatório em PDF.
"""

import os
import sys
import csv
import math
import time
import json
import argparse
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime

# Garante que o diretório atual do script esteja no sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Garante saída UTF-8 no Windows/PowerShell
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


def carregar_env(caminho_env=None):
    """
    Carrega variáveis do arquivo .env.
    Tenta usar python-dotenv; caso contrário, usa carregador nativo.
    """
    candidatos = [
        caminho_env,
        os.path.join(os.path.dirname(__file__), ".env"),
        os.path.join(os.getcwd(), ".env"),
        os.path.join(os.path.dirname(__file__), "..", ".env"),
    ]

    for c in candidatos:
        if c and os.path.isfile(c):
            try:
                from dotenv import load_dotenv
                load_dotenv(c)
                print(
                    f"📄 Configurações carregadas do arquivo (dotenv): "
                    f"{os.path.abspath(c)}"
                )
                return True

            except ImportError:
                try:
                    with open(c, mode="r", encoding="utf-8") as f:
                        for linha in f:
                            linha = linha.strip()

                            if not linha or linha.startswith("#"):
                                continue

                            if "=" in linha:
                                chave, valor = linha.split("=", 1)
                                chave = chave.strip()
                                valor = valor.strip().strip("'\"")

                                if chave and chave not in os.environ:
                                    os.environ[chave] = valor

                    print(
                        f"📄 Configurações carregadas do arquivo (nativo): "
                        f"{os.path.abspath(c)}"
                    )
                    return True

                except Exception as e:
                    print(f"⚠️ Erro ao ler arquivo .env ({c}): {e}")

    return False


# Carrega o .env logo no início da execução
carregar_env()


# ================= Configurações Padrão =================

DEFAULT_CEMADEN_URL = os.environ.get(
    "CEMADEN_URL",
    "https://sws.cemaden.gov.br/PED/rest"
)

DEFAULT_CEMADEN_SGAA_URL = os.environ.get(
    "CEMADEN_SGAA_URL",
    "https://sgaa.cemaden.gov.br/SGAA/rest/controle-token/tokens"
)

DEFAULT_CEMADEN_EMAIL = os.environ.get("CEMADEN_EMAIL", "")
DEFAULT_CEMADEN_PASSWORD = os.environ.get("CEMADEN_PASSWORD", "")
DEFAULT_CEMADEN_TOKEN = os.environ.get("CEMADEN_TOKEN", "")

DEFAULT_SUPABASE_URL = os.environ.get(
    "SUPABASE_URL",
    "https://dzhfqsftxdkauwgrxgdf.supabase.co"
)

DEFAULT_SUPABASE_KEY = (
    os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    or os.environ.get("SUPABASE_KEY")
    or ""
)

COD_IBGE_MUNICIPIO = os.environ.get("COD_IBGE_MUNICIPIO", "3547809")

RAIO_INFLUENCIA_KM = float(
    os.environ.get("RAIO_INFLUENCIA_KM", 3.0)
)

INTERVALO_MINUTOS = int(
    os.environ.get("INTERVALO_MINUTOS", 10)
)

MOCK_SUPABASE = os.environ.get(
    "MOCK_SUPABASE",
    "true"
).lower() in ("true", "1", "yes")

# Dois registros a até esta distância (km) são considerados o mesmo ponto.
# 0.02 km = 20 m: tolera diferença de arredondamento/precisão numérica.
TOLERANCIA_DUPLICIDADE_KM = float(
    os.environ.get("TOLERANCIA_DUPLICIDADE_KM", 0.02)
)

# Status (separados por vírgula) de registros origem='cemaden' que NÃO devem
# bloquear novos alertas (ex.: "resolvido,encerrado"). Por padrão fica vazio:
# qualquer registro 'cemaden' existente bloqueia (comportamento original,
# conservador contra duplicidade). Só preencha depois de conferir o schema/regras
# reais de status da tabela zonas_risco.
STATUS_IGNORADOS_DUPLICIDADE = {
    s.strip().lower()
    for s in os.environ.get("STATUS_IGNORADOS_DUPLICIDADE", "").split(",")
    if s.strip()
}


# ================= Funções de Suporte =================

def resolver_caminho(nome_arquivo):
    """
    Encontra os arquivos CSV tanto se executado de alert_service/
    quanto da raiz do projeto.
    """
    candidatos = [
        os.path.join(
            os.path.dirname(__file__),
            "..",
            "documentacao",
            nome_arquivo
        ),
        os.path.join("documentacao", nome_arquivo),
        os.path.join(os.path.dirname(__file__), nome_arquivo),
        nome_arquivo
    ]

    for c in candidatos:
        if os.path.exists(c):
            return os.path.abspath(c)

    raise FileNotFoundError(
        f"Arquivo '{nome_arquivo}' não encontrado "
        "nos diretórios esperados."
    )


def haversine_km(lat1, lon1, lat2, lon2):
    """
    Calcula a distância geodésica em quilômetros
    entre duas coordenadas WGS84.
    """
    R = 6371.0

    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)

    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2) ** 2
    )

    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

    return R * c


def _para_float(valor, permitir_negativo=False):
    """
    Converte para float de forma segura.
    Retorna None quando o valor está ausente, vazio, não numérico,
    NaN/inf ou (para chuva) negativo. Ausência NUNCA vira 0.0.
    """
    if valor is None or isinstance(valor, bool):
        return None

    try:
        if isinstance(valor, str):
            valor = valor.strip().replace(",", ".")
            if valor == "":
                return None
        v = float(valor)
    except (TypeError, ValueError):
        return None

    if math.isnan(v) or math.isinf(v):
        return None

    if v < 0 and not permitir_negativo:
        return None

    return v


def carregar_pluviometros(caminho_csv):
    """Carrega os pluviômetros do CEMADEN."""
    pluviometros = {}
    ignoradas = 0

    with open(caminho_csv, mode="r", encoding="utf-8") as f:
        leitor = csv.DictReader(f, delimiter=";")

        for linha in leitor:
            try:
                cod = linha["codEstacao"].strip()

                lat = float(
                    linha["latitude"].replace(",", ".")
                )

                lon = float(
                    linha["longitude"].replace(",", ".")
                )

                nome = linha.get("nomeEstacao", cod).strip()

                pluviometros[cod] = {
                    "codEstacao": cod,
                    "nome": nome,
                    "latitude": lat,
                    "longitude": lon
                }

            except (ValueError, KeyError, AttributeError):
                ignoradas += 1
                continue

    if ignoradas:
        print(
            f"⚠️ {ignoradas} linha(s) inválida(s) ignorada(s) "
            f"em {os.path.basename(caminho_csv)}."
        )

    return pluviometros


def carregar_pontos_vulnerabilidade(caminho_csv):
    """
    Carrega os pontos com vulnerabilidade e precipitação
    máxima tolerada em milímetros.
    """
    pontos = []
    ignoradas = 0

    with open(caminho_csv, mode="r", encoding="utf-8") as f:
        leitor = csv.DictReader(f, delimiter=",")

        for linha in leitor:
            try:
                ponto = {
                    "id": linha.get("id"),
                    "bairro_regiao": linha.get(
                        "bairro_regiao", ""
                    ).strip(),
                    "endereco": linha.get(
                        "endereco", ""
                    ).strip(),
                    "latitude": float(
                        linha["latitude"].replace(",", ".")
                    ),
                    "longitude": float(
                        linha["longitude"].replace(",", ".")
                    ),
                    "vulnerabilidade": linha.get(
                        "vulnerabilidade", ""
                    ).strip(),
                    "tolerancia_mm": float(
                        linha[
                            "precipitacao_maxima_tolerada_mm"
                        ].replace(",", ".")
                    )
                }

                pontos.append(ponto)

            except (ValueError, KeyError, AttributeError):
                ignoradas += 1
                continue

    if ignoradas:
        print(
            f"⚠️ {ignoradas} linha(s) inválida(s) ignorada(s) "
            f"em {os.path.basename(caminho_csv)} "
            "(esses pontos NÃO serão monitorados)."
        )

    return pontos


def mapear_areas_influencia(
    pontos_vulneraveis,
    pluviometros,
    raio_km=RAIO_INFLUENCIA_KM
):
    """
    Associa a cada endereço vulnerável os pluviômetros
    que estão dentro do raio de influência.
    """
    mapeamento = []

    for ponto in pontos_vulneraveis:
        estacoes_vizinhas = []

        for cod, pluv in pluviometros.items():
            dist = haversine_km(
                ponto["latitude"],
                ponto["longitude"],
                pluv["latitude"],
                pluv["longitude"]
            )

            if dist <= raio_km:
                estacoes_vizinhas.append({
                    "codEstacao": cod,
                    "nome": pluv["nome"],
                    "distancia_km": round(dist, 2)
                })

        estacoes_vizinhas.sort(
            key=lambda x: x["distancia_km"]
        )

        mapeamento.append({
            "ponto": ponto,
            "estacoes": estacoes_vizinhas
        })

    return mapeamento


# ================= Integração CEMADEN =================

def autenticar_cemaden(
    email,
    password,
    sgaa_url=DEFAULT_CEMADEN_SGAA_URL
):
    """
    Solicita um novo token JWT ao SGAA do CEMADEN.
    Endpoint: /SGAA/rest/controle-token/tokens
    """
    import ssl

    if not email or not password:
        raise ValueError(
            "Email ou senha do CEMADEN não informados."
        )

    payload = json.dumps({
        "email": email,
        "password": password
    }).encode("utf-8")

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json"
    }

    req = urllib.request.Request(
        sgaa_url,
        data=payload,
        headers=headers,
        method="POST"
    )

    def _executar(ctx):
        with urllib.request.urlopen(
            req,
            timeout=20,
            context=ctx
        ) as resp:
            return json.loads(
                resp.read().decode("utf-8")
            )

    try:
        ctx = ssl.create_default_context()
        corpo = _executar(ctx)

    except urllib.error.HTTPError as e:
        msg = e.read().decode(
            "utf-8",
            errors="replace"
        )

        raise RuntimeError(
            f"Erro HTTP {e.code} ao autenticar "
            f"no CEMADEN SGAA: {msg}"
        )

    except urllib.error.URLError as e:
        if "CERTIFICATE_VERIFY_FAILED" in str(e):
            ctx_sem_verif = ssl._create_unverified_context()
            corpo = _executar(ctx_sem_verif)
        else:
            raise

    token = corpo.get("token")
    tempo_exp = corpo.get("timeToExp", "N/A")

    if not token:
        msg_erro = (
            corpo.get("Alerta")
            or corpo.get("mensagem")
            or corpo
        )

        raise RuntimeError(
            f"Falha na autenticação do CEMADEN: {msg_erro}"
        )

    print(
        "🔑 [CEMADEN SGAA] Novo token JWT gerado "
        f"com sucesso (válido por ~{tempo_exp} min)."
    )

    return token


def consultar_cemaden_acumulados(
    cemaden_url,
    token,
    codibge=COD_IBGE_MUNICIPIO
):
    """
    Consulta os acumulados recentes de chuva do município.
    Endpoint: /pcds-acum/acumulados-recentes
    """
    import ssl

    url = (
        f"{cemaden_url.rstrip('/')}"
        f"/pcds-acum/acumulados-recentes"
        f"?codibge={codibge}"
    )

    headers = {
        "Accept": "application/json",
        "token": token
    }

    req = urllib.request.Request(
        url,
        headers=headers,
        method="GET"
    )

    try:
        ctx = ssl.create_default_context()

        with urllib.request.urlopen(
            req,
            timeout=20,
            context=ctx
        ) as resp:

            if resp.status == 200:
                return json.loads(
                    resp.read().decode("utf-8")
                )

            raise RuntimeError(
                f"Erro na API CEMADEN: HTTP {resp.status}"
            )

    except urllib.error.HTTPError:
        raise

    except urllib.error.URLError as e:
        if "CERTIFICATE_VERIFY_FAILED" in str(e):
            ctx_sem_verif = ssl._create_unverified_context()

            with urllib.request.urlopen(
                req,
                timeout=20,
                context=ctx_sem_verif
            ) as resp:

                if resp.status == 200:
                    return json.loads(
                        resp.read().decode("utf-8")
                    )

                raise RuntimeError(
                    f"Erro na API CEMADEN: HTTP {resp.status}"
                )

        raise


class CemadenSessao:
    """
    Gerenciador de sessão com a API do CEMADEN.
    Renova automaticamente o JWT caso expire.
    """

    def __init__(
        self,
        token=None,
        email=None,
        password=None,
        sgaa_url=None,
        ped_url=None
    ):
        self.token = token.strip() if token else ""
        self.email = email.strip() if email else ""
        self.password = password.strip() if password else ""

        self.sgaa_url = (
            sgaa_url or DEFAULT_CEMADEN_SGAA_URL
        )

        self.ped_url = ped_url or DEFAULT_CEMADEN_URL

    def tem_credenciais(self):
        return bool(
            self.token
            or (self.email and self.password)
        )

    def obter_token(self, forcar_renovacao=False):
        """Retorna o token ativo, renovando se necessário."""
        if not self.token or forcar_renovacao:
            if self.email and self.password:
                self.token = autenticar_cemaden(
                    self.email,
                    self.password,
                    self.sgaa_url
                )

            elif not self.token:
                return None

        return self.token

    def consultar_acumulados(self, codibge):
        """
        Consulta os dados pluviométricos.
        Se o token expirar, renova via SGAA e repete a consulta.
        """
        token = self.obter_token()

        if not token:
            raise ValueError(
                "Nenhum token disponível e sem credenciais "
                "de email/senha para autenticação."
            )

        try:
            return consultar_cemaden_acumulados(
                self.ped_url,
                token,
                codibge
            )

        except urllib.error.HTTPError as e:
            if e.code == 401 and self.email and self.password:
                print(
                    "⚠️ [CEMADEN] Token expirado ou rejeitado "
                    "(HTTP 401). Renovando automaticamente via SGAA..."
                )

                token = self.obter_token(
                    forcar_renovacao=True
                )

                return consultar_cemaden_acumulados(
                    self.ped_url,
                    token,
                    codibge
                )

            raise


def normalizar_medicoes_cemaden(dados, mapeamento):
    """
    Valida e normaliza a resposta do CEMADEN.

    Retorna (medicoes_por_estacao, mensagem_erro).
    Se mensagem_erro não for None, a resposta NÃO é utilizável e a rodada
    deve ser interrompida: ausência/invalidez de dados jamais é tratada
    como 0 mm.
    """
    if not isinstance(dados, list):
        return None, (
            "Resposta inesperada do CEMADEN "
            f"(esperada lista, recebido {type(dados).__name__})."
        )

    if not dados:
        return None, "CEMADEN retornou lista vazia de acumulados."

    medicoes = {}

    for item in dados:
        if not isinstance(item, dict):
            continue

        cod = item.get("codestacao")

        if cod is None:
            continue

        # Normaliza para str: a API pode devolver int, o CSV usa str.
        medicoes[str(cod).strip()] = item

    if not medicoes:
        return None, (
            "Resposta do CEMADEN sem nenhum registro com 'codestacao'."
        )

    codigos_mapeados = {
        str(est["codEstacao"]).strip()
        for item in mapeamento
        for est in item["estacoes"]
    }

    if codigos_mapeados and not (codigos_mapeados & set(medicoes)):
        return None, (
            "Nenhuma das estações mapeadas aparece na resposta do CEMADEN."
        )

    return medicoes, None


# ================= Integração Supabase =================

class InsercaoNaoConfirmada(RuntimeError):
    """O Supabase não confirmou a gravação do alerta."""


class AtualizacaoStatusNaoConfirmada(RuntimeError):
    """O Supabase não confirmou a atualização de status da região vulnerável."""


def obter_zonas_ativas_supabase(
    supabase_url,
    supabase_key
):
    """
    Recupera todas as regiões vulneráveis cadastradas na tabela zonas_risco
    (exceto marcadores sintéticos de teste_integracao), independentemente do
    status atual ('normal' ou 'alerta'), permitindo alternar o status conforme
    as leituras do CEMADEN.

    Retorna:
        Lista de regiões cadastradas, se a consulta funcionar.
        None, se ocorrer erro na consulta (a rodada deve ser interrompida).
    """

    if not supabase_key:
        print(
            "❌ Chave do Supabase não configurada."
        )
        return None

    url = (
        f"{supabase_url.rstrip('/')}"
        f"/rest/v1/zonas_risco"
        f"?select=id,latitude,longitude,status,origem"
    )

    headers = {
        "apikey": supabase_key,
        "Authorization": f"Bearer {supabase_key}",
        "Accept": "application/json"
    }

    req = urllib.request.Request(
        url,
        headers=headers,
        method="GET"
    )

    try:
        with urllib.request.urlopen(
            req,
            timeout=15
        ) as resp:

            dados = json.loads(
                resp.read().decode("utf-8")
            )

        if not isinstance(dados, list):
            raise ValueError(
                "resposta inesperada do Supabase "
                f"({type(dados).__name__})"
            )

        return [
            z for z in dados
            if not (
                isinstance(z, dict)
                and str(z.get("origem") or "").strip().lower() == "teste_integracao"
            )
        ]

    except urllib.error.HTTPError as e:
        err_msg = e.read().decode("utf-8", errors="replace")[:300]

        if e.code == 404 or "PGRST205" in err_msg or "Could not find the table" in err_msg:
            print(
                "❌ Tabela 'public.zonas_risco' não existe ainda no Supabase!"
            )
            print(
                "   A API REST do Supabase não permite CREATE TABLE automático."
            )
            print(
                "   Execute uma única vez o arquivo 'alert_service/seed.sql' "
                "no SQL Editor do painel do Supabase."
            )
            print(
                "   Assim que a tabela existir, este script fará o SEED automático "
                "de todas as regiões vulneráveis do CSV."
            )
        else:
            print(
                f"❌ Erro HTTP {e.code} ao consultar regiões vulneráveis no Supabase: {err_msg}"
            )
            print(
                "⚠️ Esta rodada será interrompida para evitar "
                "inconsistências de status."
            )

        return None

    except Exception as e:
        print(
            "❌ Erro ao consultar regiões vulneráveis "
            f"no Supabase: {e}"
        )

        print(
            "⚠️ Esta rodada será interrompida para evitar "
            "inconsistências de status."
        )

        return None


def montar_zonas_ativas(zonas):
    """
    Converte as zonas retornadas pelo Supabase em uma lista de (lat, lon)
    floats, aceitando números e strings numéricas.

    Registros cujo status esteja em STATUS_IGNORADOS_DUPLICIDADE não bloqueiam.
    Retorna (lista_de_coordenadas, qtd_ignoradas_por_status, qtd_invalidas).
    """
    ativas = []
    ignoradas = 0
    invalidas = 0

    for z in zonas:
        if not isinstance(z, dict):
            invalidas += 1
            continue

        status = str(z.get("status") or "").strip().lower()

        if status in STATUS_IGNORADOS_DUPLICIDADE:
            ignoradas += 1
            continue

        lat = _para_float(z.get("latitude"), permitir_negativo=True)
        lon = _para_float(z.get("longitude"), permitir_negativo=True)

        if lat is None or lon is None:
            invalidas += 1
            continue

        ativas.append((lat, lon))

    return ativas, ignoradas, invalidas


def ponto_ja_alertado(
    latitude,
    longitude,
    coordenadas_ativas,
    tolerancia_km=TOLERANCIA_DUPLICIDADE_KM
):
    """
    True se já existe alerta automático a até `tolerancia_km` do ponto.
    Comparação por distância (robusta a arredondamento e a números
    retornados como string).
    """
    return any(
        haversine_km(latitude, longitude, lat, lon) <= tolerancia_km
        for lat, lon in coordenadas_ativas
    )


def inserir_alerta_supabase(
    supabase_url,
    supabase_key,
    latitude,
    longitude,
    status="alerta",
    mock=False
):
    """
    Insere um alerta automático do CEMADEN na tabela zonas_risco.

    Todo registro criado por esta função recebe:
        origem = "cemaden"

    Se mock=True, simula a inserção sem gravar no Supabase
    (nenhuma requisição é feita) e o retorno traz "simulado": True.

    Em modo real, só retorna normalmente quando o Supabase CONFIRMA a
    gravação (HTTP 200/201 + registro com id). Qualquer outra situação
    levanta exceção — nunca é tratada como sucesso.
    """

    if mock:
        print(
            "   [MOCK SUPABASE] 📦 Simulação de INSERT "
            "na tabela public.zonas_risco:"
        )

        print(
            f"                   -> latitude={latitude}, "
            f"longitude={longitude}, "
            f"status='{status}', origem='cemaden'"
        )

        return [{
            "id": "mock-simulado",
            "latitude": latitude,
            "longitude": longitude,
            "status": status,
            "origem": "cemaden",
            "simulado": True
        }]

    if not supabase_key:
        raise InsercaoNaoConfirmada(
            "Chave do Supabase ausente; inserção não realizada."
        )

    url = (
        f"{supabase_url.rstrip('/')}"
        f"/rest/v1/zonas_risco"
    )

    payload = json.dumps({
        "latitude": latitude,
        "longitude": longitude,
        "status": status,
        "origem": "cemaden"
    }).encode("utf-8")

    headers = {
        "apikey": supabase_key,
        "Authorization": f"Bearer {supabase_key}",
        "Content-Type": "application/json",
        "Prefer": "return=representation"
    }

    req = urllib.request.Request(
        url,
        data=payload,
        headers=headers,
        method="POST"
    )

    try:
        with urllib.request.urlopen(
            req,
            timeout=15
        ) as resp:

            http_status = getattr(resp, "status", None)
            corpo = resp.read().decode("utf-8")

    except urllib.error.HTTPError as e:
        err_msg = e.read().decode(
            "utf-8",
            errors="replace"
        )[:300]

        if e.code in (401, 403):
            print(
                f"❌ Erro {e.code} no Supabase: "
                "permissão negada para INSERT na tabela zonas_risco."
            )

            print(
                "   Verifique se SUPABASE_SERVICE_ROLE_KEY "
                "está configurada corretamente no .env."
            )

        else:
            print(
                f"❌ Erro HTTP {e.code} ao inserir "
                f"no Supabase: {err_msg}"
            )

        raise

    except (urllib.error.URLError, TimeoutError, OSError) as e:
        print(
            "❌ Falha de comunicação com o Supabase "
            f"ao inserir o alerta: {e}"
        )
        raise

    if http_status not in (200, 201):
        raise InsercaoNaoConfirmada(
            f"Supabase respondeu HTTP {http_status} ao inserir o alerta."
        )

    try:
        dados = json.loads(corpo) if corpo else None
    except json.JSONDecodeError:
        dados = None

    if (
        not isinstance(dados, list)
        or not dados
        or not isinstance(dados[0], dict)
        or dados[0].get("id") is None
    ):
        raise InsercaoNaoConfirmada(
            "Supabase não devolveu o registro inserido; gravação não "
            "confirmada. Confira a tabela zonas_risco (a próxima rodada "
            "verificará duplicidade antes de inserir)."
        )

    return dados


def indexar_regioes_cadastradas(zonas):
    """
    Converte os registros da tabela zonas_risco em uma lista estruturada com
    id, coordenadas e status normalizado ('alerta', 'normal', etc.).
    """
    registros = []
    invalidas = 0

    for z in zonas:
        if not isinstance(z, dict):
            invalidas += 1
            continue

        lat = _para_float(z.get("latitude"), permitir_negativo=True)
        lon = _para_float(z.get("longitude"), permitir_negativo=True)
        if lat is None or lon is None:
            invalidas += 1
            continue

        status_norm = str(z.get("status") or "normal").strip().lower()

        registros.append({
            "id": z.get("id"),
            "latitude": lat,
            "longitude": lon,
            "status": status_norm,
            "origem": str(z.get("origem") or "").strip().lower(),
        })

    return registros, invalidas


def encontrar_regioes_no_ponto(
    latitude,
    longitude,
    registros_banco,
    tolerancia_km=TOLERANCIA_DUPLICIDADE_KM
):
    """
    Retorna as regiões vulneráveis cadastradas no banco dentro de `tolerancia_km` do ponto.
    """
    return [
        r for r in registros_banco
        if haversine_km(latitude, longitude, r["latitude"], r["longitude"]) <= tolerancia_km
    ]


def atualizar_status_regiao_supabase(
    supabase_url,
    supabase_key,
    zona_id,
    novo_status,
    latitude=None,
    longitude=None,
    mock=False
):
    """
    Atualiza (PATCH) o status de uma região vulnerável existente na tabela zonas_risco
    para 'alerta' (quando chove acima da tolerância) ou 'normal' (quando normaliza),
    preservando o cadastro permanente da região no banco.
    """
    if mock:
        icone = "🚨" if novo_status == "alerta" else "🌤️"
        print(
            f"   [MOCK SUPABASE] {icone} Simulação de UPDATE (PATCH) "
            "na tabela public.zonas_risco:"
        )
        print(
            f"                   -> id={zona_id}, latitude={latitude}, "
            f"longitude={longitude}, status='{novo_status}'"
        )
        return [{
            "id": zona_id,
            "latitude": latitude,
            "longitude": longitude,
            "status": novo_status,
            "simulado": True
        }]

    if not supabase_key:
        raise AtualizacaoStatusNaoConfirmada(
            "Chave do Supabase ausente; atualização de status não realizada."
        )

    if zona_id is None:
        raise AtualizacaoStatusNaoConfirmada(
            "ID da região ausente; atualização de status não realizada."
        )

    id_seguro = urllib.parse.quote(str(zona_id), safe="")
    url = (
        f"{supabase_url.rstrip('/')}"
        f"/rest/v1/zonas_risco"
        f"?id=eq.{id_seguro}"
    )

    payload = json.dumps({
        "status": novo_status,
        "origem": "cemaden"
    }).encode("utf-8")

    headers = {
        "apikey": supabase_key,
        "Authorization": f"Bearer {supabase_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Prefer": "return=representation"
    }

    req = urllib.request.Request(
        url,
        data=payload,
        headers=headers,
        method="PATCH"
    )

    try:
        with urllib.request.urlopen(
            req,
            timeout=15
        ) as resp:
            http_status = getattr(resp, "status", None)
            corpo = resp.read().decode("utf-8")

    except urllib.error.HTTPError as e:
        err_msg = e.read().decode(
            "utf-8",
            errors="replace"
        )[:300]

        if e.code in (401, 403):
            print(
                f"❌ Erro {e.code} no Supabase: "
                "permissão negada para UPDATE (PATCH) na tabela zonas_risco."
            )
            print(
                "   Verifique se SUPABASE_SERVICE_ROLE_KEY "
                "está configurada corretamente no .env."
            )
        else:
            print(
                f"❌ Erro HTTP {e.code} ao atualizar status "
                f"no Supabase: {err_msg}"
            )
        raise

    except (urllib.error.URLError, TimeoutError, OSError) as e:
        print(
            "❌ Falha de comunicação com o Supabase "
            f"ao atualizar status da região: {e}"
        )
        raise

    if http_status not in (200, 204):
        raise AtualizacaoStatusNaoConfirmada(
            f"Supabase respondeu HTTP {http_status} ao atualizar status para '{novo_status}'."
        )

    if http_status == 204:
        return [{"id": zona_id, "status": novo_status}]

    try:
        dados = json.loads(corpo) if corpo else None
    except json.JSONDecodeError:
        dados = None

    if not isinstance(dados, list) or not dados:
        raise AtualizacaoStatusNaoConfirmada(
            f"Supabase não confirmou a atualização da região (id={zona_id} -> status='{novo_status}'). "
            "Verifique se SUPABASE_SERVICE_ROLE_KEY está preenchida (chaves públicas anon não têm permissão de UPDATE)."
        )

    return dados


def sincronizar_seed_regioes_supabase(
    supabase_url,
    supabase_key,
    mapeamento,
    regioes_banco,
    mock=False
):
    """
    Garante que todas as regiões vulneráveis do CSV existam na tabela zonas_risco.
    Para cada região ausente no banco, realiza o seed automático com status='normal'.
    """
    faltantes = []
    for item in mapeamento:
        ponto = item["ponto"]
        if not encontrar_regioes_no_ponto(
            ponto["latitude"],
            ponto["longitude"],
            regioes_banco
        ):
            faltantes.append(ponto)

    if not faltantes:
        return 0, 0

    print(
        f"🌱 [SEED] {len(faltantes)} região(ões) vulnerável(is) do CSV ainda não "
        "consta(m) em public.zonas_risco. Iniciando cadastro automático (status='normal')..."
    )

    criadas = 0
    falhas = 0

    for ponto in faltantes:
        try:
            res = inserir_alerta_supabase(
                supabase_url,
                supabase_key,
                ponto["latitude"],
                ponto["longitude"],
                status="normal",
                mock=mock
            )

            if not res:
                raise InsercaoNaoConfirmada(
                    "Supabase não confirmou o seed da região."
                )

            novo_id = (
                res[0].get("id")
                if isinstance(res, list) and res and isinstance(res[0], dict)
                else None
            )

            regioes_banco.append({
                "id": novo_id,
                "latitude": ponto["latitude"],
                "longitude": ponto["longitude"],
                "status": "normal",
                "origem": "cemaden",
            })
            criadas += 1

            prefixo = "[MOCK] " if mock else ""
            print(
                f"   🌱 {prefixo}Seed realizado: {ponto['bairro_regiao']} "
                f"({ponto['latitude']}, {ponto['longitude']}) -> status='normal' (id={novo_id})"
            )

        except Exception as e:
            falhas += 1
            print(
                f"   ❌ Erro no seed da região {ponto['bairro_regiao']}: {e}"
            )

    return criadas, falhas


# ================= Ciclo de Verificação =================

def _resultado_rodada(ok=False, **extra):
    resultado = {
        "ok": ok,
        "alertas_disparados": 0,
        "alertas_simulados": 0,
        "regioes_normalizadas": 0,
        "normalizacoes_simuladas": 0,
        "falhas_insercao": 0,
        "falhas_atualizacao": 0,
        "pontos_sem_dados": 0,
    }
    resultado.update(extra)
    return resultado


def executar_rodada(
    mapeamento,
    cemaden_sessao,
    supabase_url,
    supabase_key,
    codibge,
    modo_simulado=False,
    mock_supabase=False,
    total_pluviometros=20,
    modo_auth="",
    intervalo=10,
    raio_km=3.0,
    gerar_pdf=True,
    caminho_pdf=None
):
    """
    Executa uma rodada de verificação.

    Retorna um dict com "ok" (False se a rodada foi interrompida ou houve
    falha de inserção) e os contadores da rodada.
    """
    timestamp_atual = datetime.now().strftime(
        "%Y-%m-%d %H:%M:%S"
    )

    print(
        f"\n[{timestamp_atual}] "
        "🛰️ Iniciando verificação de precipitação..."
    )

    usa_dados_simulados = (
        modo_simulado or not cemaden_sessao.tem_credenciais()
    )

    # Proteção em profundidade: dados simulados NUNCA geram INSERT real.
    if usa_dados_simulados and not mock_supabase:
        print(
            "🛡️ Dados de chuva simulados: forçando MOCK do Supabase "
            "(nenhum INSERT real será feito)."
        )
        mock_supabase = True

    # 1. Obter medições de chuva das estações

    medicoes_por_estacao = {}

    if usa_dados_simulados:

        if not modo_simulado:
            print(
                "ℹ️ Credenciais do CEMADEN não configuradas. "
                "Utilizando valores de chuva simulados."
            )

        import random

        for item in mapeamento:
            for est in item["estacoes"]:
                cod = str(est["codEstacao"]).strip()

                if cod not in medicoes_por_estacao:
                    medicoes_por_estacao[cod] = {
                        "codestacao": cod,
                        "acc1hr": round(
                            random.uniform(5.0, 35.0),
                            1
                        ),
                        "acc24hr": round(
                            random.uniform(15.0, 60.0),
                            1
                        )
                    }

    else:
        try:
            dados_cemaden = (
                cemaden_sessao.consultar_acumulados(
                    codibge=codibge
                )
            )

        except urllib.error.HTTPError as e:
            print(
                f"[ERRO] Falha ao consultar o CEMADEN: HTTP {e.code}."
            )
            print(
                "[ERRO] Rodada interrompida. Nenhum alerta foi gerado "
                "e nenhum dado foi alterado."
            )
            return _resultado_rodada()

        except Exception as e:
            print(
                f"[ERRO] Falha ao consultar o CEMADEN: {e}"
            )
            print(
                "[ERRO] Rodada interrompida. Nenhum alerta foi gerado "
                "e nenhum dado foi alterado."
            )
            return _resultado_rodada()

        medicoes_por_estacao, erro_dados = normalizar_medicoes_cemaden(
            dados_cemaden,
            mapeamento
        )

        if erro_dados:
            print(f"[ERRO] Dados do CEMADEN inutilizáveis: {erro_dados}")
            print(
                "[ERRO] Rodada interrompida. Nenhum alerta será gerado "
                "com dados incompletos."
            )
            return _resultado_rodada()

    # 2. Consultar todas as regiões vulneráveis cadastradas em zonas_risco.

    if mock_supabase and not supabase_key:
        print(
            "ℹ️ MOCK sem chave do Supabase: consulta de regiões "
            "ignorada (nenhuma escrita real será feita)."
        )
        zonas_existentes = []

    else:
        zonas_existentes = obter_zonas_ativas_supabase(
            supabase_url,
            supabase_key
        )

        if zonas_existentes is None:
            print(
                "🛑 Rodada cancelada: não foi possível "
                "consultar as regiões vulneráveis no banco."
            )
            return _resultado_rodada()

    regioes_banco, invalidas = indexar_regioes_cadastradas(
        zonas_existentes
    )

    if invalidas:
        print(
            f"⚠️ {invalidas} registro(s) em zonas_risco com coordenadas "
            "inválidas não puderam ser comparados."
        )

    # 2.1. Auto-seed: garante que todas as regiões do CSV existam em zonas_risco (status='normal')
    seed_criadas, falhas_seed = sincronizar_seed_regioes_supabase(
        supabase_url,
        supabase_key,
        mapeamento,
        regioes_banco,
        mock=mock_supabase
    )

    alertas_disparados = 0
    alertas_simulados = 0
    regioes_normalizadas = 0
    normalizacoes_simuladas = 0
    falhas_insercao = falhas_seed
    falhas_atualizacao = 0
    pontos_avaliados = []
    pontos_sem_dados = []

    maior_chuva_geral_24h = 0.0
    maior_chuva_geral_1h = 0.0

    # 3. Avaliar cada ponto vulnerável

    for item in mapeamento:
        ponto = item["ponto"]
        estacoes = item["estacoes"]
        tol = ponto["tolerancia_mm"]

        if not estacoes:
            print(
                f"⚠️ {ponto['bairro_regiao']}: "
                f"Nenhuma estação a menos de {raio_km} km."
            )
            continue

        # Somente leituras válidas. Estação sem dado NÃO vira 0 mm.
        leituras = []

        for est in estacoes:
            med = medicoes_por_estacao.get(
                str(est["codEstacao"]).strip()
            )

            if not med:
                continue

            acc1 = _para_float(med.get("acc1hr"))
            acc24 = _para_float(med.get("acc24hr"))

            if acc1 is None and acc24 is None:
                continue

            relevante = max(
                acc1 if acc1 is not None else 0.0,
                (acc24 if acc24 is not None else 0.0) * 0.5
            )

            leituras.append((est, acc1, acc24, relevante))

        if not leituras:
            print(
                f"⚠️ {ponto['bairro_regiao']}: sem medição válida das "
                "estações vizinhas. Ponto NÃO avaliado "
                "(ausência de dado não é 0 mm)."
            )
            pontos_sem_dados.append(ponto["bairro_regiao"])
            continue

        maior_chuva_1h = max(
            (a1 for _, a1, _, _ in leituras if a1 is not None),
            default=0.0
        )

        maior_chuva_24h = max(
            (a24 for _, _, a24, _ in leituras if a24 is not None),
            default=0.0
        )

        # Estação de referência: a que mais contribui para o limiar
        # (em empate, a mais próxima, pois a lista vem ordenada por distância).
        estacao_mais_chuvosa = leituras[0][0]
        chuva_relevante = leituras[0][3]

        for est, _, _, rel in leituras:
            if rel > chuva_relevante:
                chuva_relevante = rel
                estacao_mais_chuvosa = est

        maior_chuva_geral_1h = max(
            maior_chuva_geral_1h,
            maior_chuva_1h
        )

        maior_chuva_geral_24h = max(
            maior_chuva_geral_24h,
            maior_chuva_24h
        )

        limiar_excedido = (
            chuva_relevante >= tol
        )

        nome_est_ref = estacao_mais_chuvosa["nome"]

        dist_est_ref = estacao_mais_chuvosa.get(
            "distancia_km",
            0.0
        )

        print(
            f"📍 {ponto['bairro_regiao']} "
            f"| Tol: {tol}mm "
            f"| Chuva detectada: "
            f"1h={maior_chuva_1h}mm, "
            f"24h={maior_chuva_24h}mm "
            f"({nome_est_ref})"
        )

        status_supabase_desc = "Normal ✅"

        regioes_no_ponto = encontrar_regioes_no_ponto(
            ponto["latitude"],
            ponto["longitude"],
            regioes_banco
        )

        if limiar_excedido:

            if regioes_no_ponto:
                pendentes_alerta = [
                    r for r in regioes_no_ponto
                    if r["status"] != "alerta"
                ]

                if not pendentes_alerta:
                    print(
                        "   ℹ️ Região já está com status='alerta' "
                        "no Supabase. Nenhuma alteração necessária."
                    )
                    status_supabase_desc = "Em alerta 🚨"

                else:
                    print(
                        f"   🚨 LIMIAR EXCEDIDO "
                        f"({chuva_relevante}mm >= {tol}mm)! "
                        "Mudando status da região para 'alerta'..."
                    )

                    atualizou_todas = True

                    for reg in pendentes_alerta:
                        try:
                            res_upd = atualizar_status_regiao_supabase(
                                supabase_url,
                                supabase_key,
                                reg.get("id"),
                                "alerta",
                                latitude=reg["latitude"],
                                longitude=reg["longitude"],
                                mock=mock_supabase
                            )

                            if not res_upd:
                                raise AtualizacaoStatusNaoConfirmada(
                                    "Supabase não confirmou a ativação do alerta."
                                )

                        except Exception as e:
                            falhas_atualizacao += 1
                            atualizou_todas = False

                            print(
                                f"   ❌ Erro ao ativar alerta "
                                f"(id={reg.get('id')}) no Supabase: {e}"
                            )

                        else:
                            reg["status"] = "alerta"

                            if mock_supabase:
                                alertas_simulados += 1
                                print(
                                    "   ✅ [MOCK] Região colocada em 'alerta' "
                                    f"para {ponto['endereco']} (id={reg.get('id')})!"
                                )
                            else:
                                alertas_disparados += 1
                                print(
                                    "   ✅ Região colocada em 'alerta' no Supabase "
                                    f"para {ponto['endereco']} (id={reg.get('id')})!"
                                )

                    if not atualizou_todas:
                        status_supabase_desc = "Erro ao ativar ❌"
                    elif mock_supabase:
                        status_supabase_desc = "Alerta simulado 🧪"
                    else:
                        status_supabase_desc = "Alerta ativado 🚨"

            else:
                print(
                    f"   🚨 LIMIAR EXCEDIDO "
                    f"({chuva_relevante}mm >= {tol}mm)! "
                    "Região ainda não cadastrada no banco — inserindo com status='alerta'..."
                )

                try:
                    resultado = inserir_alerta_supabase(
                        supabase_url,
                        supabase_key,
                        ponto["latitude"],
                        ponto["longitude"],
                        status="alerta",
                        mock=mock_supabase
                    )

                    if not resultado:
                        raise InsercaoNaoConfirmada(
                            "Supabase não confirmou a inserção da região em alerta."
                        )

                except Exception as e:
                    falhas_insercao += 1
                    print(f"   ❌ Erro ao inserir região no Supabase: {e}")
                    status_supabase_desc = "Erro no envio ❌"

                else:
                    novo_id = (
                        resultado[0].get("id")
                        if isinstance(resultado, list) and resultado and isinstance(resultado[0], dict)
                        else None
                    )
                    regioes_banco.append({
                        "id": novo_id,
                        "latitude": ponto["latitude"],
                        "longitude": ponto["longitude"],
                        "status": "alerta",
                        "origem": "cemaden",
                    })

                    if mock_supabase:
                        alertas_simulados += 1
                        print(
                            "   ✅ [MOCK] Região criada em 'alerta' "
                            f"para {ponto['endereco']}!"
                        )
                        status_supabase_desc = "Alerta simulado 🧪"
                    else:
                        alertas_disparados += 1
                        print(
                            "   ✅ Região criada em 'alerta' no Supabase "
                            f"para {ponto['endereco']}!"
                        )
                        status_supabase_desc = "Alerta ativado 🚨"

        else:
            regioes_em_alerta = [
                r for r in regioes_no_ponto
                if r["status"] == "alerta"
            ]

            if regioes_em_alerta:
                print(
                    f"   🌤️ CLIMA NORMALIZADO "
                    f"({chuva_relevante}mm < {tol}mm)! "
                    "Mudando status da região para 'normal'..."
                )

                normalizou_todas = True

                for reg in regioes_em_alerta:
                    try:
                        res_norm = atualizar_status_regiao_supabase(
                            supabase_url,
                            supabase_key,
                            reg.get("id"),
                            "normal",
                            latitude=reg["latitude"],
                            longitude=reg["longitude"],
                            mock=mock_supabase
                        )

                        if not res_norm:
                            raise AtualizacaoStatusNaoConfirmada(
                                "Supabase não confirmou a normalização do status."
                            )

                    except Exception as e:
                        falhas_atualizacao += 1
                        normalizou_todas = False

                        print(
                            f"   ❌ Erro ao mudar status para 'normal' "
                            f"(id={reg.get('id')}) no Supabase: {e}"
                        )

                    else:
                        reg["status"] = "normal"

                        if mock_supabase:
                            normalizacoes_simuladas += 1
                            print(
                                "   ✅ [MOCK] Status alterado para 'normal' "
                                f"em {ponto['endereco']} (id={reg.get('id')})!"
                            )
                        else:
                            regioes_normalizadas += 1
                            print(
                                "   ✅ Status alterado para 'normal' no Supabase "
                                f"em {ponto['endereco']} (id={reg.get('id')})!"
                            )

                if not normalizou_todas:
                    status_supabase_desc = "Erro ao normalizar ❌"
                elif mock_supabase:
                    status_supabase_desc = "Normalizado (mock) 🧪"
                else:
                    status_supabase_desc = "Normalizado 🌤️"

        pontos_avaliados.append({
            "bairro_regiao": ponto["bairro_regiao"],
            "endereco": ponto["endereco"],
            "latitude": ponto["latitude"],
            "longitude": ponto["longitude"],
            "tolerancia_mm": tol,
            "chuva_1h": maior_chuva_1h,
            "chuva_24h": maior_chuva_24h,
            "chuva_relevante": chuva_relevante,
            "estacao_referencia": nome_est_ref,
            "distancia_km": dist_est_ref,
            "limiar_excedido": limiar_excedido,
            "status_supabase": status_supabase_desc,
            "estacoes_vizinhas": estacoes
        })

    print(
        "🏁 Verificação concluída. "
        f"Regiões colocadas em alerta: {alertas_disparados} | "
        f"Regiões voltadas a normal: {regioes_normalizadas}"
    )

    if alertas_simulados:
        print(f"🧪 Ativações de alerta simuladas (mock): {alertas_simulados}")

    if normalizacoes_simuladas:
        print(
            "🧪 Normalizações de status simuladas (mock): "
            f"{normalizacoes_simuladas}"
        )

    if falhas_insercao:
        print(f"❌ Falhas de inserção nesta rodada: {falhas_insercao}")

    if falhas_atualizacao:
        print(f"❌ Falhas de atualização de status nesta rodada: {falhas_atualizacao}")

    if pontos_sem_dados:
        print(
            f"⚠️ Pontos sem medição válida: {len(pontos_sem_dados)} "
            f"({', '.join(pontos_sem_dados)})"
        )

    # 4. Geração do relatório PDF

    if gerar_pdf:
        try:
            from report_pdf import gerar_relatorio_pdf

            dados_relatorio = {
                "timestamp": timestamp_atual,
                "municipio": (
                    f"Santo André (IBGE: {codibge})"
                ),
                "intervalo": intervalo,
                "raio_km": raio_km,
                "modo_auth": modo_auth,
                "mock_supabase": mock_supabase,
                "total_pluviometros": total_pluviometros,
                "estacoes_ativas": len(
                    medicoes_por_estacao
                ),
                "pontos_avaliados": pontos_avaliados,
                "alertas_disparados": alertas_disparados,
                "alertas_simulados": alertas_simulados,
                "regioes_normalizadas": regioes_normalizadas,
                "normalizacoes_simuladas": normalizacoes_simuladas,
                "falhas_insercao": falhas_insercao,
                "falhas_atualizacao": falhas_atualizacao,
                "pontos_sem_dados": pontos_sem_dados,
                "maior_chuva_24h": maior_chuva_geral_24h,
                "maior_chuva_1h": maior_chuva_geral_1h,
            }

            pdf_salvo = gerar_relatorio_pdf(
                dados_relatorio,
                caminho_saida=caminho_pdf
            )

            print(
                f"📄 [PDF] Relatório gerado com sucesso: "
                f"{pdf_salvo}"
            )

        except Exception as e:
            print(
                f"⚠️ Erro ao gerar relatório PDF: {e}"
            )

    return _resultado_rodada(
        ok=(falhas_insercao == 0 and falhas_atualizacao == 0),
        alertas_disparados=alertas_disparados,
        alertas_simulados=alertas_simulados,
        regioes_normalizadas=regioes_normalizadas,
        normalizacoes_simuladas=normalizacoes_simuladas,
        falhas_insercao=falhas_insercao,
        falhas_atualizacao=falhas_atualizacao,
        pontos_sem_dados=len(pontos_sem_dados),
    )


# ================= Função Principal =================

def main():
    parser = argparse.ArgumentParser(
        description=(
            "Serviço de Alertas de Alagamento "
            "(alert_service)"
        )
    )

    parser.add_argument(
        "--intervalo",
        type=int,
        default=None,
        help="Intervalo em minutos entre consultas"
    )

    parser.add_argument(
        "--raio",
        type=float,
        default=None,
        help="Raio de influência em km (padrão: 3.0)"
    )

    parser.add_argument(
        "--tolerancia",
        type=float,
        default=None,
        help="Sobrescreve em memória a tolerância (mm) de todos os pontos para testes (ex.: --tolerancia 1.0)"
    )

    parser.add_argument(
        "--env-file",
        type=str,
        default=None,
        help="Caminho para arquivo .env customizado"
    )

    parser.add_argument(
        "--once",
        action="store_true",
        help="Executa apenas uma rodada e finaliza"
    )

    parser.add_argument(
        "--simular",
        action="store_true",
        help="Simula medições de chuva para testes sem API"
    )

    parser.add_argument(
        "--mock-supabase",
        action="store_true",
        help="Força mock na inserção do Supabase"
    )

    parser.add_argument(
        "--cemaden-email",
        type=str,
        default=None,
        help="Email para login no CEMADEN SGAA"
    )

    parser.add_argument(
        "--cemaden-password",
        type=str,
        default=None,
        help="Senha para login no CEMADEN SGAA"
    )

    parser.add_argument(
        "--cemaden-token",
        type=str,
        default=None,
        help="Token JWT estático do CEMADEN"
    )

    parser.add_argument(
        "--pdf-path",
        type=str,
        default=None,
        help="Caminho do arquivo PDF gerado"
    )

    parser.add_argument(
        "--sem-pdf",
        action="store_true",
        help="Desabilita a geração do relatório em PDF"
    )

    args = parser.parse_args()

    if args.env_file:
        carregar_env(args.env_file)

    intervalo = (
        args.intervalo
        or int(
            os.environ.get(
                "INTERVALO_MINUTOS",
                INTERVALO_MINUTOS
            )
        )
    )

    raio = (
        args.raio
        or float(
            os.environ.get(
                "RAIO_INFLUENCIA_KM",
                RAIO_INFLUENCIA_KM
            )
        )
    )

    mock_supabase = (
        args.mock_supabase
        or (
            os.environ.get(
                "MOCK_SUPABASE",
                "true"
            ).lower() in ("true", "1", "yes")
        )
    )

    cemaden_email = (
        args.cemaden_email
        or os.environ.get(
            "CEMADEN_EMAIL",
            DEFAULT_CEMADEN_EMAIL
        )
    )

    cemaden_password = (
        args.cemaden_password
        or os.environ.get(
            "CEMADEN_PASSWORD",
            DEFAULT_CEMADEN_PASSWORD
        )
    )

    cemaden_token = (
        args.cemaden_token
        or os.environ.get(
            "CEMADEN_TOKEN",
            DEFAULT_CEMADEN_TOKEN
        )
    )

    cemaden_sgaa_url = os.environ.get(
        "CEMADEN_SGAA_URL",
        DEFAULT_CEMADEN_SGAA_URL
    )

    cemaden_url = os.environ.get(
        "CEMADEN_URL",
        DEFAULT_CEMADEN_URL
    )

    codibge = os.environ.get(
        "COD_IBGE_MUNICIPIO",
        COD_IBGE_MUNICIPIO
    )

    supabase_url = os.environ.get(
        "SUPABASE_URL",
        DEFAULT_SUPABASE_URL
    )

    supabase_key = (
        os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        or os.environ.get("SUPABASE_KEY")
        or DEFAULT_SUPABASE_KEY
    )

    # Impede gravacao de dados simulados no Supabase real.
    if args.simular or (
        not (cemaden_email and cemaden_password)
        and not cemaden_token
    ):
        if not mock_supabase:
            print(
                "Dados de chuva simulados ou "
                "credenciais CEMADEN ausentes."
            )
            print(
                "Ativando MOCK SUPABASE automaticamente "
                "para impedir alertas falsos."
            )

        mock_supabase = True

    cemaden_sessao = CemadenSessao(
        token=cemaden_token,
        email=cemaden_email,
        password=cemaden_password,
        sgaa_url=cemaden_sgaa_url,
        ped_url=cemaden_url
    )

    modo_auth = "Simulação (sem credenciais)"

    if cemaden_email and cemaden_password:
        modo_auth = "Automática via SGAA"

    elif cemaden_token:
        modo_auth = "Token JWT estático pré-configurado"

    print("=" * 70)

    print(
        "🌊 SERVIÇO DE ALERTAS DE ALAGAMENTO "
        "(ALERT_SERVICE)"
    )

    print(
        f"⏱️ Intervalo: a cada {intervalo} minutos "
        f"| 🎯 Raio de Influência: {raio} km"
    )

    print(
        f"📍 Município IBGE: {codibge} (Santo André)"
    )

    print(
        f"🔑 Autenticação CEMADEN: {modo_auth}"
    )

    print(
        "🗄️ Modo Supabase: "
        + (
            "MOCK ATIVO (simulação local de INSERT)"
            if mock_supabase
            else "PRODUÇÃO (gravação real no Supabase)"
        )
    )

    print(
        "📄 Relatório PDF: "
        + (
            "Habilitado (alert_service/relatorio_alertas.pdf)"
            if not args.sem_pdf
            else "Desabilitado"
        )
    )

    print("=" * 70)

    # Carregar arquivos de dados

    caminho_pluv = resolver_caminho(
        "pluviometros_santo_andre.csv"
    )

    caminho_vuln = resolver_caminho(
        "vulnerabilidade_alagamentos_santo_andre.csv"
    )

    pluviometros = carregar_pluviometros(
        caminho_pluv
    )

    pontos_vuln = carregar_pontos_vulnerabilidade(
        caminho_vuln
    )

    if args.tolerancia is not None:
        print(
            f"🧪 [TESTE] Sobrescrevendo tolerância de todos os pontos para {args.tolerancia} mm "
            "(arquivo CSV preservado sem alterações)."
        )
        for p in pontos_vuln:
            p["tolerancia_mm"] = args.tolerancia

    mapeamento = mapear_areas_influencia(
        pontos_vuln,
        pluviometros,
        raio_km=raio
    )

    print(
        f"📦 Pluviômetros carregados: "
        f"{len(pluviometros)}"
    )

    print(
        f"📦 Pontos de vulnerabilidade: "
        f"{len(pontos_vuln)}"
    )

    print("-" * 70)

    print(
        "🗺️ Mapeamento de Influência Espacial "
        f"(raio <= {raio} km):"
    )

    for m in mapeamento:
        p = m["ponto"]

        nomes_est = [
            f"{e['nome']} ({e['distancia_km']}km)"
            for e in m["estacoes"]
        ]

        print(
            f" • {p['bairro_regiao']} "
            f"(tolera {p['tolerancia_mm']}mm) "
            f"➔ {len(m['estacoes'])} estações: "
            f"{', '.join(nomes_est[:3])}"
        )

    print("-" * 70)

    codigo_saida = 0

    try:
        while True:

            resultado = executar_rodada(
                mapeamento=mapeamento,
                cemaden_sessao=cemaden_sessao,
                supabase_url=supabase_url,
                supabase_key=supabase_key,
                codibge=codibge,
                modo_simulado=args.simular,
                mock_supabase=mock_supabase,
                total_pluviometros=len(pluviometros),
                modo_auth=modo_auth,
                intervalo=intervalo,
                raio_km=raio,
                gerar_pdf=not args.sem_pdf,
                caminho_pdf=args.pdf_path
            )

            if args.once:
                print(
                    "\nFlag --once informada. "
                    "Encerrando execução."
                )

                if not resultado["ok"]:
                    codigo_saida = 1

                break

            print(
                f"\n⏳ Próxima consulta em {intervalo} minutos... "
                "Pressione Ctrl+C para parar."
            )

            time.sleep(intervalo * 60)

    except KeyboardInterrupt:
        print(
            "\n\n🛑 Serviço encerrado pelo usuário."
        )

    if codigo_saida:
        sys.exit(codigo_saida)


if __name__ == "__main__":
    main()