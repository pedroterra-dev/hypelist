import sqlite3
from rawg import proximos, tudo
from flask import Flask, render_template, request, redirect, url_for, flash

app = Flask(__name__)
app.secret_key = "troque-esta-chave"
BANCO = "hypelist.db"

# Dados de exemplo (inventados). Depois troque por APIs ou banco de dados.
NOTICIAS = [
    {"titulo": "Estúdio revela novo RPG de mundo aberto", "tag": "Anúncio", "resumo": "Texto de exemplo da notícia principal do dia."},
    {"titulo": "Atualização traz modo cooperativo", "tag": "Update", "resumo": "Texto de exemplo sobre a atualização."},
    {"titulo": "Campeonato confirma etapa no Brasil", "tag": "eSports", "resumo": "Texto de exemplo sobre o campeonato."},
]
OFERTAS = [
    {"nome": "Jogo Exemplo Delta", "loja": "Steam", "de": 199.90, "por": 79.96},
    {"nome": "Jogo Exemplo Ômega", "loja": "Epic", "de": 149.90, "por": 37.47},
]
GIFTCARDS = [
    {"nome": "Steam", "valores": [20, 50, 100]},
    {"nome": "PlayStation", "valores": [60, 100, 250]},
    {"nome": "Xbox", "valores": [50, 100, 200]},
]

def conectar():
    con = sqlite3.connect(BANCO)
    con.execute("CREATE TABLE IF NOT EXISTS alertas (email TEXT, jogo TEXT, UNIQUE(email, jogo))")
    return con

@app.context_processor
def injetar_ticker():
    return {"ticker": NOTICIAS}

@app.route("/")
def inicio():
    geral, secoes = tudo()
    return render_template("index.html", noticias=NOTICIAS, destaques=geral[:3],
                           secoes=secoes, ofertas=OFERTAS)

@app.route("/noticias")
def noticias():
    return render_template("noticias.html", noticias=NOTICIAS)

@app.route("/calendario")
def calendario():
    return render_template("calendario.html", jogos=proximos())

@app.route("/ofertas", methods=["GET", "POST"])
def ofertas():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        jogo = request.form.get("jogo", "").strip()
        if email and jogo:
            con = conectar()
            with con:
                con.execute("INSERT OR IGNORE INTO alertas VALUES (?, ?)", (email, jogo))
            con.close()
            flash(f"Alerta salvo para {jogo}.")
        return redirect(url_for("ofertas"))
    return render_template("ofertas.html", ofertas=OFERTAS)

@app.route("/giftcards")
def giftcards():
    return render_template("giftcards.html", cards=GIFTCARDS)

if __name__ == "__main__":
    from livereload import Server

    app.config["TEMPLATES_AUTO_RELOAD"] = True
    servidor = Server(app.wsgi_app)
    servidor.watch("templates/*.html")
    servidor.watch("static/*.css")
    servidor.serve(port=5000)