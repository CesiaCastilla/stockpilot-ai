# CLAUDE.md

Guía para Claude Code en este repositorio.

## Proyecto

StockPilot es un backend en Python con un agente de IA que controla el stock de unidades 0 km en la red de concesionarios de una automotriz. Detecta concesionarios con faltantes y unidades con mucho tiempo en playa (aging), propone transferencias o asignaciones, las valida con reglas deterministas y las deja pendientes hasta que una persona las aprueba por API.

Principio central: **la IA propone, el código valida y una persona decide.**

Es un proyecto de portfolio para postular a una pasantía de Desarrollo Backend + IA. La autora viene de QA Automation (más de 5 años) y está dando el salto a desarrollo backend.

## Propuesta completa

Todas las decisiones de alcance, arquitectura, stack, testing y roadmap están en el documento de la propuesta:
https://claude.ai/artifact/XBpKidW3WkfdBCRa7BKkWt

Leelo con las herramientas de Claude Docs antes de planificar una fase nueva. Si algo de este archivo contradice el documento, preguntá cuál vale.

## Cómo trabajar con la autora

- Conversación en español. Código, nombres, docstrings y README en inglés.
- Explicá el porqué de cada decisión técnica: el objetivo también es aprender y poder defender el código en una entrevista.
- Trabajá en pasos chicos y revisables, una funcionalidad por vez.
- No hagas commit, push ni crees ramas o PRs sin que la autora lo pida.
- Al cerrar una funcionalidad hecha con ayuda de IA, proponé la entrada correspondiente para `AI_USAGE.md`: qué se delegó, cómo se validó y qué errores se corrigieron.

## Stack (decidido)

- Python 3.12, uv con `pyproject.toml`
- FastAPI + Uvicorn, Pydantic v2, pydantic-settings
- PostgreSQL 17, SQLAlchemy 2.0 (modelos tipados con `Mapped`), Alembic
- LangGraph sobre LangChain, con checkpointer de PostgreSQL
- Modelo de IA: Gemini (capa gratuita de Google AI Studio) como principal y Ollama como alternativa local. Se elige con `LLM_PROVIDER` y `LLM_MODEL`; una sola función crea el modelo con `init_chat_model`.
- httpx + tenacity para clientes externos
- APScheduler para jobs locales; n8n es un extra
- pytest, pytest-cov, respx, Testcontainers, pytest-bdd; colección Postman ejecutada con Newman en CI
- Ruff, mypy, pre-commit, structlog
- Docker + Docker Compose, GitHub Actions; despliegue en AWS como extra (serverless: Lambda, Aurora Serverless v2 con configuración express, EventBridge Scheduler, ECR, Parameter Store; infraestructura con Terraform; solo región us-east-2)

## Arquitectura y reglas

Layout `src/stockpilot/` con capas:

- `api/`: rutas FastAPI. Sin lógica de negocio.
- `services/`: reglas de negocio (cobertura, aging, validador de órdenes).
- `domain/`: VIN, estados de la unidad, errores de dominio. Sin dependencias de frameworks.
- `repositories/`: único lugar que habla con la base.
- `models/` (ORM) y `schemas/` (Pydantic) separados.
- `integrations/`: un cliente por API externa (NHTSA vPIC, Georef, DolarApi, ArgentinaDatos), con timeout, reintentos y error de dominio propio.
- `agents/`: grafo LangGraph, herramientas y prompts.
- `workflows/`: jobs programados.
- `core/`: configuración y logs.

Reglas:

- Las herramientas del agente llaman a servicios o repositorios ya testeados; el agente nunca escribe SQL libre.
- Toda propuesta del agente pasa por el validador antes de convertirse en una orden pendiente.
- Las dependencias se inyectan (FastAPI `Depends`), para poder reemplazarlas en los tests.
- Tipado estricto: el código nuevo tiene que pasar mypy.

## Testing

- Los tests no usan red ni el modelo real: APIs externas con respx y el LLM con `FakeChatModel` de LangChain.
- Integración con PostgreSQL real vía Testcontainers.
- Las evals del agente con el modelo real llevan la marca `eval`, corren solo con `--evals` y nunca en CI.
- Meta de cobertura: 80% o más en servicios y validadores.
- Cada funcionalidad nueva viene con sus tests en el mismo cambio.

## Seguridad y confidencialidad

- Ninguna clave en el código ni en Git: todo por variables de entorno, documentado en `.env.example`.
- Solo datos ficticios generados por `scripts/seed.py`. La capa gratuita de Gemini puede usar lo que recibe.
- No usar marcas ni logos de automotrices reales, ni datos o detalles del empleo actual o anterior de la autora. El dominio está tomado como referencia de su última experiencia laboral, sin nombrar al cliente.

## Git

- Rama principal: `main`. Ramas por funcionalidad y PR hacia `main`.
- Conventional Commits: `feat:`, `fix:`, `test:`, `docs:`, `refactor:`, `chore:`, `ci:`.
- CI (Ruff, mypy, pytest) tiene que pasar antes de mergear.

## Comandos

```bash
uv sync                                   # instalar dependencias
uv run pre-commit install                 # chequeos antes de cada commit (Ruff, mypy, tests unitarios, archivos)
docker compose run --build --rm api python scripts/seed.py  # en contenedores: base, migraciones y seed (primero)
docker compose up -d                      # API y scheduler (al arrancar, el scheduler sincroniza coordenadas)
docker compose up -d db                   # solo PostgreSQL 17, para correr la app con uv
docker compose --profile n8n up -d        # además n8n en :5678 (workflow en n8n/daily_detection.json)
docker compose exec n8n n8n import:workflow --input=/workflows/daily_detection.json  # importar el workflow (queda inactivo)
uv run alembic upgrade head               # aplicar migraciones
uv run python scripts/seed.py             # red ficticia: 30 concesionarios, 2.000 unidades, 180 días de ventas (--reset para regenerar)
uv run python -m stockpilot.workflows.sync_dealer_locations  # coordenadas y nombres oficiales de concesionarios (Georef)
uv run python -m stockpilot.workflows.daily_detection   # detección diaria una vez: cobertura, aging y agente si hay faltantes que se pueden cubrir
uv run python -m stockpilot.workflows.scheduler         # coordenadas a las 02:00 y al arrancar, detección a las 06:00
uv run alembic revision --autogenerate -m "describe change"  # nueva migración (revisarla siempre)
uv run fastapi dev src/stockpilot/main.py # API en :8000 (/health, /docs)
uv run python scripts/check_llm.py        # prueba el modelo de IA configurado (una llamada; necesita GOOGLE_API_KEY o Ollama)
uv run pytest                             # tests (sin evals); los de integración necesitan Docker
uv run pytest -m "not integration"        # solo unitarios, sin Docker
uv run pytest --cov                       # con cobertura (mínimo 80%, como en CI)
docker run --rm --network host -v ./postman:/etc/newman postman/newman:6.1.3-alpine run stockpilot.postman_collection.json  # colección de Postman (con la API levantada)
docker run --rm --network host --user "$(id -u):$(id -g)" -e HOME=/tmp -v ./docs/images:/work -w /work mcr.microsoft.com/playwright:v1.65.1-noble sh -c "npm install --prefix /tmp playwright@1.65.1 && NODE_PATH=/tmp/node_modules node take_screenshots.js"  # capturas del README (API con seed en :8000)
docker build --target lambda -t stockpilot:lambda .   # imagen de las funciones Lambda (api, agent, task); en AWS se construye para arm64
docker run --rm -p 9000:8080 -e DATABASE_URL=... stockpilot:lambda stockpilot.lambda_handlers.task  # una función con el emulador de Lambda; invocarla con:
curl -s -X POST localhost:9000/2015-03-31/functions/function/invocations -d '{"task":"migrate"}'
# AWS (us-east-2, con `aws login --profile stockpilot` y AWS_PROFILE=stockpilot). Antes de cada apply, revisar el plan con la autora.
terraform -chdir=deploy/terraform/bootstrap apply     # una vez: bucket del estado y repositorio ECR (estado local, no borrarlo)
docker run --privileged --rm tonistiigi/binfmt --install arm64  # emulación arm64 (se pierde al reiniciar)
docker buildx build --platform linux/arm64 --target lambda --provenance=false --load -t stockpilot:lambda-arm64 .  # imagen para AWS; se sube a ECR con el commit como tag (el repositorio no deja pisar tags)
terraform -chdir=deploy/terraform init -backend-config="bucket=$(terraform -chdir=deploy/terraform/bootstrap output -raw state_bucket)"
terraform -chdir=deploy/terraform plan -out=main.tfplan  # necesita deploy/terraform/terraform.tfvars (image_tag y budget_email; fuera de Git)
terraform -chdir=deploy/terraform apply main.tfplan
# CD: cada push a main con el CI en verde despliega solo (.github/workflows/deploy.yml, runner arm, rol OIDC en la variable AWS_DEPLOY_ROLE_ARN); a mano: Actions → Deploy → Run workflow
uv run pytest --evals                     # evals del agente con el modelo real (solo con --evals, nunca en CI); reporte en tests/evals/reports/
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests scripts
```

Actualizá esta sección cuando cambien los comandos.

## Estado del roadmap

1. Base: estructura, uv, Docker, CI, modelos y Alembic, datos de prueba. **Hecha.**
2. API y negocio: CRUD, estados de la unidad y VIN, cobertura y aging, tests. **Hecha.**
3. Integraciones: vPIC, Georef, DolarApi, feriados (ArgentinaDatos), con mocks. **Hecha.**
4. Agente IA: grafo, herramientas, validador, aprobación humana, evals y job diario de detección. Hito: MVP. **Hecha.**
5. Automatización y presentación: demás jobs, runbooks, README final, Postman + Newman, despliegue en AWS (extra). **En curso.**

Actualizá este estado al cerrar cada fase.
