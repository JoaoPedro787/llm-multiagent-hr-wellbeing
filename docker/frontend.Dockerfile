# Imagem enxuta do Frontend (Frente 1): estáticos compilados (Tailwind v4) + BFF Proxy em Caddy.
FROM python:3.12-slim AS assets
ARG TAILWIND_VERSAO=v4.3.5
ADD https://github.com/tailwindlabs/tailwindcss/releases/download/${TAILWIND_VERSAO}/tailwindcss-linux-x64 /usr/local/bin/tailwindcss
RUN chmod +x /usr/local/bin/tailwindcss
WORKDIR /src
COPY servicos/a0/static servicos/a0/static
COPY servicos/a0/templates servicos/a0/templates
COPY agentes_sim/agente_sim/templates agentes_sim/agente_sim/templates
COPY agentes_sim/agente_sim/modelos/A3/sinergia-testes-estresse/app/static /tmp/form_static
RUN mkdir -p /public/static/css /public/formulario-estresse/static \
 && cp -R servicos/a0/static/js servicos/a0/static/fontes servicos/a0/static/img /public/static/ \
 && cp -R /tmp/form_static/. /public/formulario-estresse/static/ \
 && tailwindcss -i servicos/a0/static/css/entrada.css -o /public/static/css/app.css --minify

FROM caddy:2-alpine
ENV PORT=8080
COPY --from=assets /public /srv/public
COPY frontend/Caddyfile /etc/caddy/Caddyfile
EXPOSE 8080
CMD ["caddy", "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
