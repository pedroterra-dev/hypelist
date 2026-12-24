// Exemplo de uso no front-end do site
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const url = s => /^https?:\/\//i.test(s ?? "") ? esc(s) : "#";
async function carregarNoticias(categoria = "todas") {
  const r = await fetch(`http://localhost:8000/noticias?categoria=${categoria}&limite=12`);
  const dados = await r.json();
  const lista = document.querySelector("#noticias");
  lista.innerHTML = dados.noticias.map(n => `
    <article class="card-noticia">
      ${n.imagem ? `<img src="${url(n.imagem)}" alt="" loading="lazy">` : ""}
      <h3>${esc(n.titulo)}</h3>
      <p>${esc(n.resumo)}</p>
      <small>Fonte: <a href="${url(n.link)}" target="_blank" rel="noopener">${esc(n.fonte)}</a></small>
    </article>`).join("");
}
carregarNoticias();
