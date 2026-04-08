import json
import os

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from fundos import FUNDOS
from bcb import cdi_resumo, load_cdi
from cvm import calcular_rentabilidades, load_periodo

CNPJS_PATH = os.path.join(os.path.dirname(__file__), "cnpjs.json")

st.set_page_config(
    page_title="Fundos Termo",
    page_icon="📊",
    layout="wide",
)

# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------
SENHA_CORRETA = "termo2026"

if "autenticado" not in st.session_state:
    st.session_state.autenticado = False

if not st.session_state.autenticado:
    st.title("📊 Fundos Termo")
    st.markdown("###")
    col1, col2, col3 = st.columns([2, 2, 2])
    with col2:
        senha = st.text_input("Senha de acesso", type="password", placeholder="Digite a senha...")
        if st.button("Entrar", use_container_width=True):
            if senha == SENHA_CORRETA:
                st.session_state.autenticado = True
                st.rerun()
            else:
                st.error("Senha incorreta.")
    st.stop()

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

@st.cache_data(ttl=3600 * 6)
def load_data():
    if not os.path.exists(CNPJS_PATH):
        return None, None, None, None

    with open(CNPJS_PATH) as f:
        cnpj_map = json.load(f)

    cnpjs = [v["cnpj"] for v in cnpj_map.values() if v.get("cnpj")]
    if not cnpjs:
        return None, None, None, None

    df_hist = load_periodo(cnpjs, meses=13)
    if df_hist.empty:
        return None, None, None, None

    df_rent = calcular_rentabilidades(df_hist)
    df_cdi = load_cdi()
    return df_rent, df_hist, df_cdi, cnpj_map


def fmt_pct(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "—"
    return f"{v:.2f}%"


def fmt_pl(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "—"
    if v >= 1e9:
        return f"R$ {v/1e9:.2f} bi"
    if v >= 1e6:
        return f"R$ {v/1e6:.1f} mi"
    return f"R$ {v:,.0f}"


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------

col_titulo, col_btn = st.columns([6, 1])
col_titulo.title("📊 Fundos Termo — Painel de Acompanhamento")
if col_btn.button("🔄 Atualizar", use_container_width=True):
    st.cache_data.clear()
    st.rerun()

if not os.path.exists(CNPJS_PATH):
    st.warning("CNPJs ainda não mapeados. Execute primeiro:\n\n```\npython buscar_cnpjs.py\n```")
    st.stop()

result = load_data()
if result is None or result[0] is None:
    st.error("Não foi possível carregar os dados. Verifique o mapeamento de CNPJs e a conexão.")
    st.stop()

df_rent, df_hist, df_cdi, cnpj_map = result

# Monta tabela consolidada (mantém colunas numéricas para ordenação)
rows = []
for fundo in FUNDOS:
    nome = fundo["nome"]
    gestora = fundo["gestora"]
    info = cnpj_map.get(nome, {})
    cnpj = info.get("cnpj")

    base = {"Gestora": gestora, "Fundo": nome, "PL": None,
            "Rent. Mês": None, "Rent. 3M": None, "Rent. 6M": None,
            "Rent. Ano": None, "Rent. 12M": None,
            "CDI Mês %": None, "% CDI Mês": None, "cnpj": cnpj}

    if not cnpj:
        rows.append(base)
        continue

    linha = df_rent[df_rent["CNPJ_FUNDO"] == cnpj]
    if linha.empty:
        rows.append(base)
        continue

    r = linha.iloc[0]
    cdi = cdi_resumo(df_cdi, r["dt_ultimo"])

    def pct(rent, cdi_val):
        return (rent / cdi_val * 100) if (rent and cdi_val) else None

    rows.append({
        "Gestora":    gestora,
        "Fundo":      nome,
        "PL":         r["PL"],
        "Rent. Mês":  r["rent_mes"],
        "% CDI Mês":  pct(r["rent_mes"], cdi["cdi_mes"]),
        "Rent. 3M":   r["rent_3m"],
        "% CDI 3M":   pct(r["rent_3m"],  cdi["cdi_3m"]),
        "Rent. 6M":   r["rent_6m"],
        "% CDI 6M":   pct(r["rent_6m"],  cdi["cdi_6m"]),
        "Rent. 12M":  r["rent_12m"],
        "% CDI 12M":  pct(r["rent_12m"], cdi["cdi_12m"]),
        "CDI Mês %":  cdi["cdi_mes"],
        "CDI 3M %":   cdi["cdi_3m"],
        "CDI 6M %":   cdi["cdi_6m"],
        "CDI 12M %":  cdi["cdi_12m"],
        "cnpj":       cnpj,
    })

df_tabela = pd.DataFrame(rows)

# ---------------------------------------------------------------------------
# Filtros
# ---------------------------------------------------------------------------
gestoras = ["Todas"] + sorted(df_tabela["Gestora"].unique().tolist())
gestora_sel = st.selectbox("Filtrar por gestora", gestoras)
df_filtrado = df_tabela if gestora_sel == "Todas" else df_tabela[df_tabela["Gestora"] == gestora_sel]

# ---------------------------------------------------------------------------
# Cards de resumo
# ---------------------------------------------------------------------------
pl_total = df_tabela["PL"].sum()
n_fundos = df_tabela["cnpj"].notna().sum()
c1, c2, c3 = st.columns(3)
c1.metric("PL Total (fundos mapeados)", fmt_pl(pl_total))
c2.metric("Fundos com dados", f"{n_fundos} / {len(FUNDOS)}")
if not df_tabela["% CDI Mês"].dropna().empty:
    c3.metric("% CDI Médio Mês", f"{df_tabela['% CDI Mês'].mean():.0f}%")

st.divider()

# ---------------------------------------------------------------------------
# Tabela principal
# ---------------------------------------------------------------------------
# Label dinâmico do mês fechado
from datetime import date
hoje_d = date.today()
fim_mes_ant = (hoje_d.replace(day=1) - pd.Timedelta(days=1))
label_mes = fim_mes_ant.strftime("%b/%y").capitalize()  # ex: "Mar/25"

st.subheader("Rentabilidade e PL por Fundo")

df_display = df_filtrado[[
    "Gestora", "Fundo", "PL",
    "Rent. Mês", "% CDI Mês",
    "Rent. 3M",  "% CDI 3M",
    "Rent. 6M",  "% CDI 6M",
    "Rent. 12M", "% CDI 12M",
]].copy()

st.dataframe(
    df_display,
    use_container_width=True,
    hide_index=True,
    column_config={
        "PL":         st.column_config.NumberColumn("PL",                    format="R$ %.0f"),
        "Rent. Mês":  st.column_config.NumberColumn(f"Rent. {label_mes}",    format="%.2f%%"),
        "% CDI Mês":  st.column_config.NumberColumn(f"% CDI {label_mes}",    format="%.0f%%"),
        "Rent. 3M":   st.column_config.NumberColumn("Rent. 3M",              format="%.2f%%"),
        "% CDI 3M":   st.column_config.NumberColumn("% CDI 3M",              format="%.0f%%"),
        "Rent. 6M":   st.column_config.NumberColumn("Rent. 6M",              format="%.2f%%"),
        "% CDI 6M":   st.column_config.NumberColumn("% CDI 6M",              format="%.0f%%"),
        "Rent. 12M":  st.column_config.NumberColumn("Rent. 12M",             format="%.2f%%"),
        "% CDI 12M":  st.column_config.NumberColumn("% CDI 12M",             format="%.0f%%"),
    },
)

st.divider()

# ---------------------------------------------------------------------------
# Gráficos lado a lado
# ---------------------------------------------------------------------------
col_g1, col_g2 = st.columns(2)

with col_g1:
    st.subheader("PL por Fundo")
    df_pl = df_filtrado.dropna(subset=["PL"]).sort_values("PL", ascending=True)
    if not df_pl.empty:
        fig = px.bar(
            df_pl, x="PL", y="Fundo", orientation="h",
            color="Gestora", text=df_pl["PL"].apply(fmt_pl),
        )
        fig.update_traces(textposition="outside")
        fig.update_layout(height=500, xaxis_title="PL (R$)", yaxis_title="",
                          yaxis={"categoryorder": "total ascending"})
        st.plotly_chart(fig, use_container_width=True)

with col_g2:
    st.subheader("Rentabilidade vs CDI")
    periodo_opts = {"1M (fech.)": "% CDI Mês",
                    "3M":         "% CDI 3M",
                    "6M":         "% CDI 6M",
                    "12M":        "% CDI 12M"}
    periodo_sel = st.radio("Período", list(periodo_opts.keys()),
                           horizontal=True, index=3, key="radio_periodo")
    col_pct = periodo_opts[periodo_sel]

    df_g2 = df_filtrado.dropna(subset=[col_pct]).sort_values(col_pct, ascending=False)
    if not df_g2.empty:
        fig2 = px.bar(
            df_g2, x="Fundo", y=col_pct, color="Gestora",
            text=df_g2[col_pct].apply(lambda v: f"{v:.0f}%"),
        )
        fig2.add_hline(y=100, line_dash="dash", line_color="red",
                       annotation_text="100% CDI", annotation_position="top right")
        fig2.update_traces(textposition="outside")
        fig2.update_layout(height=500, xaxis_tickangle=-30,
                           yaxis_title="% do CDI", xaxis_title="")
        st.plotly_chart(fig2, use_container_width=True)

st.divider()

# ---------------------------------------------------------------------------
# Evolução do PL — linha mensal com seletor de fundos
# ---------------------------------------------------------------------------
st.subheader("Evolução do PL — últimos 12 meses")

cnpj_to_nome = {v["cnpj"]: k for k, v in cnpj_map.items() if v.get("cnpj")}
todos_fundos = sorted(df_filtrado["Fundo"].dropna().tolist())

# Top 5 por PL como default
top5 = (
    df_filtrado.dropna(subset=["PL"])
    .sort_values("PL", ascending=False)
    .head(5)["Fundo"].tolist()
)
fundos_sel = st.multiselect(
    "Selecionar fundos para exibir",
    options=todos_fundos,
    default=top5,
    key="ms_pl_ev",
)

if fundos_sel and not df_hist.empty:
    cnpjs_ev = [cnpj_map[f]["cnpj"] for f in fundos_sel if cnpj_map.get(f, {}).get("cnpj")]
    df_ev = df_hist[df_hist["CNPJ_FUNDO"].isin(cnpjs_ev)].copy()
    df_ev["Fundo"] = df_ev["CNPJ_FUNDO"].map(cnpj_to_nome)
    df_ev["Mês"] = df_ev["DT_COMPTC"].dt.to_period("M").dt.to_timestamp()

    df_mensal = (
        df_ev.sort_values("DT_COMPTC")
        .groupby(["Mês", "Fundo"])["VL_PATRIM_LIQ"]
        .last()
        .reset_index()
    )

    fig_ev = px.line(
        df_mensal, x="Mês", y="VL_PATRIM_LIQ", color="Fundo",
        markers=True,
        labels={"Mês": "", "VL_PATRIM_LIQ": "PL (R$)", "Fundo": ""},
        custom_data=["Fundo", "VL_PATRIM_LIQ"],
    )
    fig_ev.update_traces(
        hovertemplate="<b>%{customdata[0]}</b><br>%{x|%b/%Y}: R$ %{customdata[1]:,.0f}<extra></extra>"
    )
    fig_ev.update_layout(height=420, legend=dict(orientation="h", y=-0.2))
    st.plotly_chart(fig_ev, use_container_width=True)

st.caption("Dados: CVM Open Data | BCB | Atualização automática a cada 6h")
