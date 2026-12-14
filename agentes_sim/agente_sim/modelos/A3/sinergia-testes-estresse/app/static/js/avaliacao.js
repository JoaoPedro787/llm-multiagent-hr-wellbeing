// SinergIA - Testes de Estresse — lógica do formulário de avaliação
(function () {
  "use strict";
  const form = document.getElementById("form-avaliacao");
  if (!form) return;

  const toggle = document.getElementById("ativar-complementares");
  const blocoComp = document.getElementById("bloco-complementares");
  const botao = document.getElementById("botao-avaliar");
  const erro = document.getElementById("erro-form");
  const resultado = document.getElementById("resultado");
  const perguntas = Array.from(form.querySelectorAll(".pergunta"));
  const obrigatorias = perguntas.filter((p) => p.hasAttribute("data-obrigatoria"));
  const complementares = perguntas.filter((p) => !p.hasAttribute("data-obrigatoria"));
  const baseUrl = (form.dataset.baseUrl || "").replace(/\/$/, "");
  const token = form.dataset.token; // só quando o teste foi aberto pelo chat
  const rotuloBotao = botao.textContent;
  if (token) history.replaceState(null, "", `${baseUrl}/`); // o token não fica no histórico do navegador
  const CIRC = 2 * Math.PI * 62;

  const valorDe = (p) => {
    const marcado = p.querySelector("input:checked");
    return marcado ? Number(marcado.value) : null;
  };

  function atualizarProgresso() {
    perguntas.forEach((p) => p.classList.toggle("respondida", valorDe(p) !== null));
    const okObrig = obrigatorias.filter((p) => valorDe(p) !== null).length;
    let texto, pct;
    if (toggle.checked) {
      const okComp = complementares.filter((p) => valorDe(p) !== null).length;
      const total = obrigatorias.length + complementares.length;
      pct = Math.round(((okObrig + okComp) / total) * 100);
      texto = `${okObrig} de ${obrigatorias.length} prioritárias · ${okComp} de ${complementares.length} complementares`;
    } else {
      pct = Math.round((okObrig / obrigatorias.length) * 100);
      texto = `${okObrig} de ${obrigatorias.length} perguntas prioritárias respondidas`;
    }
    document.getElementById("progresso-texto").textContent = texto;
    document.getElementById("progresso-pct").textContent = pct + "%";
    document.getElementById("progresso-barra").style.width = pct + "%";
    botao.disabled = okObrig < obrigatorias.length;
    if (okObrig === obrigatorias.length) erro.hidden = true;
  }

  form.addEventListener("change", (e) => {
    if (e.target.type === "radio") {
      e.target.closest(".pergunta").classList.remove("faltando");
    }
    atualizarProgresso();
  });

  toggle.addEventListener("change", () => {
    blocoComp.hidden = !toggle.checked;
    atualizarProgresso();
  });

  const pct = (v) => (v * 100).toFixed(1).replace(".", ",") + "%";

  function mostrarResultado(dados) {
    const a = dados.avaliacao;
    const estresse = a.escores.estresse;
    const ausencia = a.escores.ausencia_estresse;
    const principal = resultado.querySelector(".resultado-principal");
    principal.classList.toggle("padrao-estresse", a.classificacao.classe === 0);
    principal.classList.toggle("padrao-ausencia", a.classificacao.classe === 1);

    document.getElementById("res-rotulo").textContent = a.classificacao.rotulo;
    document.getElementById("res-estresse").textContent = pct(estresse);
    document.getElementById("res-ausencia").textContent = pct(ausencia);
    document.getElementById("rosca-num").textContent = Math.round(estresse * 100) + "%";
    document.getElementById("rosca-estresse").setAttribute("stroke-dasharray", `${estresse * CIRC} ${CIRC}`);
    document.getElementById("rosca-ausencia").setAttribute("stroke-dasharray", `${CIRC} ${CIRC}`);
    document.getElementById("res-tipo").textContent = a.tipo_avaliacao === "simplificada" ? "Simplificada" : "Detalhada";
    document.getElementById("res-respondidas").textContent = a.resumo.perguntas_respondidas;
    document.getElementById("res-automaticas").textContent = a.resumo.variaveis_preenchidas_automaticamente;

    const aviso = document.getElementById("res-aviso");
    aviso.replaceChildren();
    const linhas = [];
    if (a.tipo_avaliacao === "simplificada") {
      linhas.push("Modo simplificado: as perguntas não respondidas foram preenchidas com os valores médios do treinamento. Seu desempenho não deve ser considerado automaticamente equivalente ao do modelo avaliado no estudo.");
    } else {
      linhas.push("Modo detalhado: as perguntas complementares respondidas substituíram os valores médios. As perguntas deixadas em branco e as 6 variáveis de referência fixa usaram a média do treinamento.");
    }
    linhas.push("Este resultado é uma estimativa preditiva e não um diagnóstico clínico.");
    (dados.avisos || []).forEach((t) => linhas.push(t));
    linhas.forEach((t) => { const p = document.createElement("p"); p.textContent = t; aviso.appendChild(p); });

    document.getElementById("res-json").textContent = JSON.stringify(a, null, 2);

    requestAnimationFrame(() => {
      document.getElementById("barra-estresse").style.width = (estresse * 100) + "%";
      document.getElementById("barra-ausencia").style.width = (ausencia * 100) + "%";
    });
    form.hidden = true;
    resultado.hidden = false;
    resultado.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const faltando = obrigatorias.filter((p) => valorDe(p) === null);
    if (faltando.length) {
      faltando.forEach((p) => p.classList.add("faltando"));
      erro.textContent = "Responda todas as perguntas prioritárias antes de avaliar.";
      erro.hidden = false;
      faltando[0].scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    const respostas = {};
    obrigatorias.forEach((p) => { respostas[p.dataset.variavel] = valorDe(p); });
    if (toggle.checked) {
      complementares.forEach((p) => { const v = valorDe(p); if (v !== null) respostas[p.dataset.variavel] = v; });
    }
    botao.disabled = true;
    botao.textContent = token ? "Enviando…" : "Avaliando…";
    try {
      const modo = toggle.checked ? "detalhada" : "simplificada";
      if (token) {
        const r = await fetch(`${baseUrl}/api/enviar`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ token, respostas, modo }),
        });
        if (!r.ok) throw new Error((await r.json()).erro || "Não foi possível enviar.");
        window.location.replace(`${baseUrl}/concluido`);
        return;
      }
      const r = await fetch(`${baseUrl}/api/prever`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ respostas, modo }),
      });
      const dados = await r.json();
      if (!r.ok) throw new Error(dados.erro || "Não foi possível avaliar.");
      mostrarResultado(dados);
    } catch (err) {
      erro.textContent = err.message || "Erro de comunicação com o servidor.";
      erro.hidden = false;
    } finally {
      botao.textContent = rotuloBotao;
      atualizarProgresso();
    }
  });

  if (!token) document.getElementById("botao-nova").addEventListener("click", () => {
    form.reset();
    perguntas.forEach((p) => p.classList.remove("faltando"));
    blocoComp.hidden = true;
    resultado.hidden = true;
    form.hidden = false;
    document.getElementById("barra-estresse").style.width = "0";
    document.getElementById("barra-ausencia").style.width = "0";
    atualizarProgresso();
    window.scrollTo({ top: 0, behavior: "smooth" });
  });

  atualizarProgresso();
})();
