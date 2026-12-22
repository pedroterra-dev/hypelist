import os
import smtplib
from email.message import EmailMessage


def enviar(para, assunto, texto):
    """Sem SMTP configurado, mostra o e-mail no terminal (bom para testar)."""
    host = os.environ.get("SMTP_HOST")
    if not host:
        print(f"\n[e-mail simulado] para={para}\nassunto={assunto}\n{texto}\n")
        return False
    msg = EmailMessage()
    msg["From"] = os.environ.get("SMTP_REMETENTE", os.environ["SMTP_USER"])
    msg["To"] = para
    msg["Subject"] = assunto
    msg.set_content(texto)
    with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", 587)), timeout=15) as servidor:
        servidor.starttls()
        servidor.login(os.environ["SMTP_USER"], os.environ["SMTP_SENHA"])
        servidor.send_message(msg)
    return True