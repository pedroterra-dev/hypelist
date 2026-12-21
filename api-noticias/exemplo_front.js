// Exemplo de uso no front-end do site
async function carregarNoticias(categoria = "todas") {
  const r = await fetch(`http://localhost:8000/noticias?categoria=${categoria}&limite=12`);
  const dados = await r.json();
  const lista = document.querySelector("#noticias");
  lista.innerHTML = dados.noticias.map(n => `
    <article class="card-noticia">
      ${n.imagem ? `<img src="${n.imagem}" alt="" loading="lazy">` : ""}
      <h3>${n.titulo}</h3>
      <p>${n.resumo}</p>
      <small>Fonte: <a href="${n.link}" target="_blank" rel="noopener">${n.fonte}</a></small>
    </article>`).join("");
}
carregarNoticias();
