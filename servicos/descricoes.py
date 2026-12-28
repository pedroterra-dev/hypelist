"""Ajustes feitos à mão, para o que nem a RAWG nem a Steam resolvem.

A chave é o número que aparece no endereço da página: /jogo/1018045 -> 1018045.
Para acrescentar um jogo, copie uma linha e troque o número e o texto.
"""

# descrição em português (vale mais que a da Steam e a da RAWG)
DESCRICOES = {
    1018045: (
        "Laufey, a guerreira que os fãs conhecem como Faye, esposa de Kratos e mãe de Atreus, é a protagonista "
        "pela primeira vez. Depois da própria morte, ela desperta em um além disputado por deuses de mitologias "
        "diferentes e precisa lutar para descobrir o que aconteceu.\n"
        "O combate mistura espada, poderes ligados às almas e ataques aéreos, com a volta do pulo livre à série. "
        "O jogo é da Santa Monica Studio e sai só para PlayStation 5."),
    490430: (
        "Refilmagem do clássico de 2003. O Príncipe da Pérsia usaria a Adaga do Tempo para voltar, acelerar, congelar e "
        "desacelerar o tempo enquanto enfrentava inimigos amaldiçoados, resolvia armadilhas e tentava salvar seu reino "
        "do Vizir traidor."),
    1019941: (
        "Samus Aran está ferida e presa em uma lua hostil, com poucas chances de escapar. Para sobreviver, ela passa "
        "a absorver a energia dos inimigos e a usar os poderes deles: é comer ou ser comida.\n"
        "É uma aventura 2D em visão lateral, na linha de Metroid Dread, com um mapa interligado para explorar, "
        "melhorias para encontrar e chefes para enfrentar. Sai só para Nintendo Switch 2."),
    1018058: (
        "Uma equipe de caçadores de fantasmas ficou famosa na internet, embora nunca tenha visto nada sobrenatural de "
        "verdade. Contratado por uma emissora de TV, o grupo viaja para um resort abandonado em uma ilha tropical, e "
        "lá as assombrações são reais.\n"
        "Como no primeiro Until Dawn, suas decisões mudam a história: todos podem sobreviver e todos podem morrer. O "
        "elenco e a trama são novos, então não é preciso ter jogado o anterior. Desenvolvido pela Firesprite para "
        "PlayStation 5."),
    264720: "Jogo de adivinhar desenhos para jogar no navegador, com temas de mangá, quadrinhos, Pokémon e videogames.",
    825322: ("Próximo jogo da série de caça a dinossauros Carnivores, da Tatem Games. O estúdio ainda não divulgou "
             "detalhes, e a data pode mudar."),
}

# jogos cancelados que a RAWG ainda lista: somem do calendário e a página avisa
CANCELADOS = {
    490430: ("A Ubisoft cancelou este remake em janeiro de 2026, depois de vários adiamentos e de uma troca de "
             "estúdio. O jogo havia sido anunciado em 2020."),
}
