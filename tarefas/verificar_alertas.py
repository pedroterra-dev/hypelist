"""Rode este arquivo por agendamento (cron): python -m tarefas.verificar_alertas"""
from servicos.alertas import verificar
from app import SITE_URL, conectar

if __name__ == "__main__":
    print(f"{verificar(conectar, SITE_URL)} aviso(s) enviado(s).")