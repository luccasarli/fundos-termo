import io
import os
import zipfile
from datetime import datetime, timedelta

import pandas as pd
import requests
from fuzzywuzzy import process

CACHE_DIR = os.path.join(os.path.dirname(__file__), "cache")
CAD_URL = "https://dados.cvm.gov.br/dados/FI/CAD/DADOS/registro_fundo_classe.zip"
INF_BASE_URL = "https://dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO/DADOS"


# ---------------------------------------------------------------------------
# Cadastro de fundos (registro_fundo_classe.zip → registro_classe.csv)
# ---------------------------------------------------------------------------

def _cad_cache_path():
    return os.path.join(CACHE_DIR, "registro_classe.parquet")


def load_cadastro(force=False):
    path = _cad_cache_path()
    if not force and os.path.exists(path):
        age = datetime.now() - datetime.fromtimestamp(os.path.getmtime(path))
        if age < timedelta(days=7):
            return pd.read_parquet(path)

    resp = requests.get(CAD_URL, timeout=60)
    resp.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(resp.content)) as z:
        with z.open("registro_classe.csv") as f:
            df = pd.read_csv(f, sep=";", encoding="latin-1", low_memory=False)

    df.columns = [c.strip() for c in df.columns]
    df = df[["CNPJ_Classe", "Denominacao_Social", "Situacao", "Tipo_Classe",
             "Classificacao_Anbima", "Patrimonio_Liquido"]].copy()
    df = df[df["Situacao"].str.strip().str.lower().str.contains("funcionamento", na=False)]
    df["Denominacao_Social"] = df["Denominacao_Social"].str.strip().str.upper()
    os.makedirs(CACHE_DIR, exist_ok=True)
    df.to_parquet(path, index=False)
    return df


def buscar_cnpj(nome_fundo: str, cadastro: pd.DataFrame, top_n=5):
    choices = cadastro["Denominacao_Social"].tolist()
    resultados = process.extract(nome_fundo.upper(), choices, limit=top_n)
    rows = []
    for item in resultados:
        match, score = item[0], item[1]
        mask = cadastro["Denominacao_Social"] == match
        if mask.any():
            row = cadastro[mask].iloc[0].to_dict()
        else:
            row = {"Denominacao_Social": match, "CNPJ_Classe": None}
        row["score"] = score
        rows.append(row)
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Informes diários (cota + PL) — coluna CNPJ_FUNDO_CLASSE na nova estrutura
# ---------------------------------------------------------------------------

def _inf_cache_path(ano, mes):
    return os.path.join(CACHE_DIR, f"inf_diario_{ano}{mes:02d}.parquet")


def _download_inf_diario(ano, mes):
    fname = f"inf_diario_fi_{ano}{mes:02d}.zip"
    url = f"{INF_BASE_URL}/{fname}"
    resp = requests.get(url, timeout=120)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(resp.content)) as z:
        with z.open(z.namelist()[0]) as f:
            df = pd.read_csv(f, sep=";", encoding="latin-1", low_memory=False)
    return df


def load_inf_diario(ano, mes, force=False):
    path = _inf_cache_path(ano, mes)
    if not force and os.path.exists(path):
        return pd.read_parquet(path)
    df = _download_inf_diario(ano, mes)
    if df is None:
        return None
    df.columns = [c.strip() for c in df.columns]

    # Normaliza nome da coluna CNPJ (mudou na RCVM 175)
    if "CNPJ_FUNDO_CLASSE" in df.columns:
        df = df.rename(columns={"CNPJ_FUNDO_CLASSE": "CNPJ_FUNDO"})
    elif "CNPJ_FUNDO" not in df.columns:
        return None

    df["DT_COMPTC"] = pd.to_datetime(df["DT_COMPTC"])
    df["VL_QUOTA"] = pd.to_numeric(df["VL_QUOTA"], errors="coerce")
    df["VL_PATRIM_LIQ"] = pd.to_numeric(df["VL_PATRIM_LIQ"], errors="coerce")
    df = df[["CNPJ_FUNDO", "DT_COMPTC", "VL_QUOTA", "VL_PATRIM_LIQ"]]
    os.makedirs(CACHE_DIR, exist_ok=True)
    df.to_parquet(path, index=False)
    return df


def load_periodo(cnpjs: list, meses: int = 13):
    """Carrega dados dos últimos `meses` meses para os CNPJs informados."""
    hoje = datetime.today()
    frames = []
    for i in range(meses):
        ref = hoje - timedelta(days=30 * i)
        df = load_inf_diario(ref.year, ref.month)
        if df is not None:
            df_filt = df[df["CNPJ_FUNDO"].isin(cnpjs)]
            frames.append(df_filt)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames).drop_duplicates().sort_values("DT_COMPTC")


# ---------------------------------------------------------------------------
# Cálculo de rentabilidade a partir de cotas
# ---------------------------------------------------------------------------

def calcular_rentabilidades(df: pd.DataFrame):
    """
    Recebe DataFrame com colunas: CNPJ_FUNDO, DT_COMPTC, VL_QUOTA, VL_PATRIM_LIQ
    Retorna DataFrame com rentabilidades por fundo.
    """
    rows = []

    for cnpj, grupo in df.groupby("CNPJ_FUNDO"):
        grupo = grupo.sort_values("DT_COMPTC").drop_duplicates("DT_COMPTC")

        def rent_entre(d_ini, d_fim):
            sub = grupo[(grupo["DT_COMPTC"] >= d_ini) & (grupo["DT_COMPTC"] <= d_fim)]
            if sub.empty or len(sub) < 2:
                return None
            cota_ini = sub.iloc[0]["VL_QUOTA"]
            cota_fim = sub.iloc[-1]["VL_QUOTA"]
            if not cota_ini or cota_ini == 0:
                return None
            return (cota_fim / cota_ini - 1) * 100

        ultimo = grupo.iloc[-1]
        dt_ultimo = ultimo["DT_COMPTC"]
        pl = ultimo["VL_PATRIM_LIQ"]

        # Último mês FECHADO
        fim_mes_ant = dt_ultimo.replace(day=1) - timedelta(days=1)
        ini_mes_ant = fim_mes_ant.replace(day=1)
        rent_mes = rent_entre(ini_mes_ant, fim_mes_ant)

        rent_3m  = rent_entre(dt_ultimo - timedelta(days=91),  dt_ultimo)
        rent_6m  = rent_entre(dt_ultimo - timedelta(days=182), dt_ultimo)
        rent_ano = rent_entre(dt_ultimo.replace(month=1, day=1), dt_ultimo)
        rent_12m = rent_entre(dt_ultimo - timedelta(days=365),  dt_ultimo)

        rows.append({
            "CNPJ_FUNDO": cnpj,
            "dt_ultimo": dt_ultimo,
            "PL": pl,
            "rent_mes": rent_mes,
            "rent_3m":  rent_3m,
            "rent_6m":  rent_6m,
            "rent_ano": rent_ano,
            "rent_12m": rent_12m,
        })

    return pd.DataFrame(rows)
