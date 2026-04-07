import os
from datetime import datetime, timedelta

import pandas as pd
import requests

# Série 12 = CDI diário (% a.d.) — Banco Central
CDI_SERIE = 12
CACHE_DIR = os.path.join(os.path.dirname(__file__), "cache")


def _cdi_cache_path():
    return os.path.join(CACHE_DIR, "cdi.parquet")


def load_cdi(force=False):
    path = _cdi_cache_path()
    if not force and os.path.exists(path):
        age = datetime.now() - datetime.fromtimestamp(os.path.getmtime(path))
        if age < timedelta(hours=12):
            return pd.read_parquet(path)

    hoje = datetime.today()
    ini = (hoje - timedelta(days=400)).strftime("%d/%m/%Y")
    fim = hoje.strftime("%d/%m/%Y")
    url = (
        f"https://api.bcb.gov.br/dados/serie/bcdata.sgs.{CDI_SERIE}/dados"
        f"?formato=json&dataInicial={ini}&dataFinal={fim}"
    )
    resp = requests.get(url, timeout=30)
    resp.raise_for_status()
    df = pd.DataFrame(resp.json())
    df["data"] = pd.to_datetime(df["data"], dayfirst=True)
    df["valor"] = pd.to_numeric(df["valor"], errors="coerce") / 100  # % a.d.
    os.makedirs(CACHE_DIR, exist_ok=True)
    df.to_parquet(path, index=False)
    return df


def acumulado_cdi(df_cdi: pd.DataFrame, d_ini, d_fim):
    """Retorna CDI acumulado (%) entre duas datas."""
    sub = df_cdi[(df_cdi["data"] >= d_ini) & (df_cdi["data"] <= d_fim)]
    if sub.empty:
        return None
    acum = ((1 + sub["valor"]).prod() - 1) * 100
    return acum


def cdi_resumo(df_cdi: pd.DataFrame, dt_ref):
    hoje = pd.Timestamp(dt_ref)

    # Último mês FECHADO (ex: se hoje é abril, mostra março completo)
    fim_mes_ant = hoje.replace(day=1) - pd.Timedelta(days=1)
    ini_mes_ant = fim_mes_ant.replace(day=1)

    ini_3m  = hoje - pd.Timedelta(days=91)
    ini_6m  = hoje - pd.Timedelta(days=182)
    ini_ano = hoje.replace(month=1, day=1)
    ini_12m = hoje - pd.Timedelta(days=365)
    return {
        "cdi_mes":  acumulado_cdi(df_cdi, ini_mes_ant, fim_mes_ant),
        "cdi_3m":   acumulado_cdi(df_cdi, ini_3m,  hoje),
        "cdi_6m":   acumulado_cdi(df_cdi, ini_6m,  hoje),
        "cdi_ano":  acumulado_cdi(df_cdi, ini_ano,  hoje),
        "cdi_12m":  acumulado_cdi(df_cdi, ini_12m,  hoje),
    }
