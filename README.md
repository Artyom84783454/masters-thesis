<div align="center">

<h1>PUSH ТА PULL МОДЕЛІ GITOPS У KUBERNETES</h1>

<p>
<b>Дослідження ефективного застосування push та pull моделей GitOps у Kubernetes</b><br>
Магістерська робота · Державний університет інтелектуальних технологій і зв’язку · Одеса, 2026
</p>

<p><em>Master's thesis: an experimental comparison of push, pull and hybrid GitOps delivery in Kubernetes</em></p>

<p>
<img src="https://img.shields.io/github/last-commit/Artyom84783454/masters-thesis?style=flat&logo=git&logoColor=white&color=E67E22" alt="last commit">
<img src="https://img.shields.io/github/languages/top/Artyom84783454/masters-thesis?style=flat&color=3776AB" alt="top language">
<img src="https://img.shields.io/github/license/Artyom84783454/masters-thesis?style=flat&color=2EA44F" alt="license">
</p>

<p><b>Інструменти та технології:</b></p>

<p>
<img src="https://img.shields.io/badge/Kubernetes-326CE5?style=for-the-badge&logo=kubernetes&logoColor=white" alt="Kubernetes">
<img src="https://img.shields.io/badge/minikube-326CE5?style=for-the-badge&logo=kubernetes&logoColor=white" alt="minikube">
<img src="https://img.shields.io/badge/Argo%20CD-EF7B4D?style=for-the-badge&logo=argo&logoColor=white" alt="Argo CD">
<img src="https://img.shields.io/badge/Jenkins-D24939?style=for-the-badge&logo=jenkins&logoColor=white" alt="Jenkins">
<img src="https://img.shields.io/badge/Gitea-609926?style=for-the-badge&logo=gitea&logoColor=white" alt="Gitea">
<img src="https://img.shields.io/badge/Helm-0F1689?style=for-the-badge&logo=helm&logoColor=white" alt="Helm">
<img src="https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white" alt="Docker">
<br>
<img src="https://img.shields.io/badge/Bash-4EAA25?style=for-the-badge&logo=gnubash&logoColor=white" alt="Bash">
<img src="https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python">
<img src="https://img.shields.io/badge/pandas-150458?style=for-the-badge&logo=pandas&logoColor=white" alt="pandas">
<img src="https://img.shields.io/badge/NumPy-013243?style=for-the-badge&logo=numpy&logoColor=white" alt="NumPy">
<img src="https://img.shields.io/badge/SciPy-8CAAE6?style=for-the-badge&logo=scipy&logoColor=white" alt="SciPy">
<img src="https://img.shields.io/badge/Matplotlib-11557C?style=for-the-badge" alt="Matplotlib">
</p>

</div>

---

## Про проєкт

У GitOps бажаний стан системи зберігається в Git, а зміни потрапляють у кластер двома способами.
У **push-моделі** CI-конвеєр після коміту сам застосовує маніфести до кластера. У **pull-моделі** агент
у кластері сам стежить за Git і приводить кластер до бажаного стану. **Гібрид** – це pull-агент, якого одразу
після коміту запускає webhook від Git-сервера, а опитування залишається резервом.

Тут зібрано технічну частину магістерської роботи: стенд, на якому три моделі доставляють **ідентичні маніфести**
в однакові кластери, сценарії вимірювань і аналізу, а також сирі дані всіх прогонів.

| Модель | Ланцюжок доставлення | Кластер |
|---|---|---|
| **Push** | `git push` → webhook Gitea → Jenkins → `kubectl apply -k` | `gitops-push` |
| **Pull** | `git push` → Argo CD опитує Git (інтервал T = 120 с + випадкова добавка J до 60 с) | `gitops-pull` |
| **Гібрид** | `git push` → webhook Gitea → Argo CD одразу оновлює застосунок | `gitops-pull` |

**Автор:** Аршинов Артем Олександрович, група ІПЗ-6.01<br>
**Науковий керівник:** Щерба Сергій Юрійович<br>
**Науковий консультант:** Глазунова Людмила Володимирівна

> **English summary.** The technical part of a master's thesis on GitOps delivery models in Kubernetes.
> An isolated testbed with two identical minikube clusters delivers identical manifests in three ways:
> push (Jenkins outside the cluster runs `kubectl apply`), pull (Argo CD polls Git) and hybrid (Argo CD
> triggered by a Gitea webhook). Six experiments measure delivery time, drift correction, overhead, rollback,
> the polling interval and behavior under component failures, with 20 runs per point in the main series.
> Key findings: the hybrid model is the fastest (1.8–27.0 s vs 9.7–34.8 s for push and 80.9–120.3 s for
> polling pull); the real upper bound of the Argo CD polling delay is 2T + J (300 s by default) rather than
> the documented 3 minutes; pull corrects drift in 0.4 s at the cost of about 311 MiB of memory per cluster.
> The repository contains the testbed, the measurement and analysis code and all raw data.

## Зміст

- [Стенд](#стенд)
- [Ключові результати](#ключові-результати)
- [Структура репозиторію](#структура-репозиторію)
- [Як відтворити](#як-відтворити)
- [Ліцензія](#ліцензія)

## Стенд

<p align="center"><img src="docs/img/fig_push_pull.png" width="860" alt="Push-модель, pull-модель і гібрид"></p>

<p align="center"><img src="docs/img/fig_stand.png" width="860" alt="Схема експериментального стенда"></p>

| Компонент | Версія |
|---|---|
| Kubernetes (minikube 1.39.0, драйвер docker, середовище containerd) | 1.37.0 |
| kubectl / Helm | 1.37.2 / 4.3.2 |
| Argo CD (Helm-чарт argo-cd 10.18.2) | 3.6.2 |
| Jenkins LTS (JDK 21) | 2.580.2 |
| Gitea | 28.4.0 |
| Docker Engine / Docker Compose | 29.8.2 / 5.5.1 |
| podinfo (тестовий застосунок) | 6.16.0 ↔ 6.17.0 |

Кожен кластер має 1 вузол, 4 vCPU і 4 ГіБ пам’яті; хост – Linux, 20 логічних CPU, 30 ГіБ. Точні версії кожного
прогону записано в `results/*/meta.json`.

Щоб порівнювалися саме моделі, а не інструменти, на стенді зафіксовано:

- **Kustomize, а не Helm,** для застосунку: Jenkins і Argo CD застосовують ті самі YAML (Helm потрібен лише для
  встановлення Argo CD).
- **Jenkins поза кластером** з окремим ServiceAccount, як у реальній push-моделі; облікові дані зберігаються поза кластером.
- **Окремі репозиторії** `apps-push` і `apps-pull`: один коміт не запускає обидві моделі одночасно.
- **Образи podinfo завантажено у вузли заздалегідь,** тому завантаження образу не входить у вимірювання.
- **Argo CD без Dex, notifications і ApplicationSet:** накладні витрати охоплюють лише ядро звіряння.
- **Quiet period Jenkins не змінено:** діє значення за замовчуванням 5 с (див. результати).

## Ключові результати

Основні серії – по 20 повторів на точку, моделі порівнювалися за медіанами і розміром ефекту Cliff’s δ.

| Показник | Push (Jenkins) | Pull з опитуванням (Argo CD) | Гібрид (Argo CD + webhook) |
|---|---|---|---|
| Медіана доставлення при 1 / 10 / 50 застосунках, с | 9,7 / 14,7 / 34,8 | 100,1 / 80,9 / 120,3 | **1,8 / 4,7 / 27,0** |
| Очікування запуску після коміту, с | 5,5–10,3 | медіана 88,1, максимум 284,8 | медіана 0,3–0,4 |
| Усунення ізольованого дрейфу | 0 з 15 без нового запуску конвеєра | **60 з 60 за 0,4 с** | так само, як у pull |
| Медіана відкату (`git revert`), с | 9,8 | 169,6 | **3,4** |
| Постійні витрати | Jenkins поза кластером: 548 МіБ | у кластері +311 МіБ пам’яті вузла, 18,5 запиту до Git за годину | як у pull |
| Поведінка при відмові | недоступний CI: зміну втрачено (3 з 3) | Git недоступний 200 с: дрейф не усувається, статус Healthy | втрачений webhook: зміну доставило опитування за 133–212 с |

**Швидкість.** Гібрид швидший за push в усіх 400 парах прогонів (Cliff’s δ = 1 при N = 1, 10 і 50). Але різниця
майже повністю припадає на очікування запуску збірки Jenkins (quiet period 5 с і такт черги до 5 с): від старту
інструмента до готовності моделі відрізняються не більше ніж на 1,9 с.

<p align="center"><img src="docs/img/e1_ready_by_n.png" width="720" alt="Час доставлення зміни за моделями й кількістю застосунків (логарифмічна шкала)"></p>

**Межа затримки опитування: 2T + J, а не 3 хвилини.** Документація Argo CD обіцяє, що зміну буде підхоплено
не пізніше ніж за 3 хв (T + J = 180 с), але в 17 % прогонів очікування було довшим, до 284,8 с. Причина – у коді
контролера: результат звіряння вважається застарілим лише через T після попереднього звіряння, а перевіряється це
на власному такті контролера з тим самим періодом T. Якщо від перевірки минуло трохи менше за T, такт пропускається,
і зміна чекає ще один. Звідси верхня межа **t ≤ 2T + J = 300 с**; жодне з 80 спостережень при T = 30, 60 і 120 с
її не перевищило. Скорочення T до 30 с зменшує затримку в 3,8 раза, але потребує в 3,9 раза більше запитів до Git
і все одно в 4,5 раза поступається гібриду.

<p align="center"><img src="docs/img/e1_poll_trigger_hist.png" width="720" alt="Очікування запуску синхронізації при опитуванні і межі T + J та 2T + J"></p>

**Самовідновлення.** Argo CD повертає ручні зміни за 0,4 с, але при повторних змінах того самого ресурсу пауза
щоразу зростає втричі: d(n) = min(2 · 3ⁿ⁻¹, 300) с. За сім змін поспіль час відновлення зріс з 0,4 до 294,8 с;
модель збігається з вимірюваннями з точністю до 0,4 с.

<p align="center"><img src="docs/img/e2b_backoff.png" width="720" alt="Зростання часу самовідновлення при повторюваному дрейфі"></p>

**Вибір моделі.** Для промислових середовищ доцільна гібридна схема з опитуванням як резервом. Pull з опитуванням –
там, де webhook неможливий (ізольована мережа), з інтервалом T, обраним з урахуванням межі 2T + J. Push – для
поодиноких і тестових кластерів, з нульовим quiet period і запуском конвеєра за розкладом. Для будь-якої pull-моделі
слід стежити за станом ресурсів і доступністю Git, а не лише за статусом Argo CD.

<p align="center"><img src="docs/img/fig_decision.png" width="760" alt="Дерево вибору моделі доставлення"></p>

## Структура репозиторію

```
masters-thesis/
├── infra/                 стенд: Gitea + Jenkins (Docker Compose), Argo CD (Helm values, Application), RBAC для push
│   ├── compose.yaml
│   ├── push-rbac.yaml
│   ├── argocd/            values.yaml, application.yaml
│   └── jenkins/           Dockerfile, plugins.txt, casc.yaml (JCasC + Job DSL)
├── scripts/               stand.sh, bootstrap-gitea.sh, make-push-kubeconfig.sh, argocd-webhook.sh, set-scale.sh
├── apps-template/         шаблон репозиторіїв застосунків: podinfo (kustomize) і Jenkinsfile
├── bench/                 сценарії вимірювань (run.py, extra.py, sampler.py) і аналізу (analyze*.py, model_multicluster.py)
├── results/               сирі дані і звіти: full/ (E1–E4), extra/ (E5, E6, права), model/, pilot/ – див. results/README.md
└── docs/img/              схеми і рисунки для цього README
```

## Як відтворити

Сценарії очікують, що репозиторій лежить у `~/gitops-thesis`, а секрети – у `~/gitops-thesis/.secrets/`.

```sh
git clone https://github.com/Artyom84783454/masters-thesis.git ~/gitops-thesis
cd ~/gitops-thesis
```

### 1. Перерахувати звіти з опублікованих даних (стенд не потрібен)

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install pandas numpy scipy matplotlib
python3 bench/analyze.py results/full                                       # таблиці й рисунки E1–E4
python3 bench/analyze_extra.py results/extra results/full                   # E5, E6
python3 bench/model_multicluster.py results/full results/extra results/model  # модель багатьох кластерів
```

Звіти записуються в `results/*/report/`. На Windows запускати з `PYTHONUTF8=1`.

### 2. Підняти стенд

Потрібні Linux, Docker Engine з Compose, minikube, kubectl і Helm (версії – у таблиці вище); кластери займають
2 × 4 ГіБ пам’яті, ще потрібне місце для Jenkins і Gitea. Порядок нижче відновлено за конфігурацією і метаданими
прогону (`results/full/meta.json`), тож перед повторенням його варто звірити.

1. Кластери (адреси вузлів фіксовані, на них посилаються compose і сценарії):
   ```sh
   minikube start -p gitops-push --driver=docker --container-runtime=containerd \
     --cpus=4 --memory=4096 --kubernetes-version=v1.37.0 --static-ip=192.168.200.2
   minikube start -p gitops-pull --driver=docker --container-runtime=containerd \
     --cpus=4 --memory=4096 --kubernetes-version=v1.37.0 --static-ip=192.168.201.2
   ```
   і завантажити образи podinfo 6.16.0 та 6.17.0 в обидва вузли (`minikube image load`).
2. Секрети: створити `.secrets/gitea-admin-password` і `.secrets/jenkins-admin-password`.
3. Кластер push: `scripts/make-push-kubeconfig.sh` (застосовує `infra/push-rbac.yaml` і записує `.secrets/kubeconfig-push`).
4. Gitea і Jenkins: `docker compose -f infra/compose.yaml up -d`, потім `scripts/bootstrap-gitea.sh`.
5. Кластер pull: Helm-реліз `argocd` у namespace `argocd` з чарта argo/argo-cd 10.18.2 і `infra/argocd/values.yaml`,
   потім `kubectl --context gitops-pull apply -f infra/argocd/application.yaml`.
6. Перевірка: `scripts/stand.sh status`.

| Сервіс | Адреса |
|---|---|
| Gitea | http://localhost:3000 |
| Jenkins | http://localhost:8081 |
| Argo CD | http://192.168.201.2:30080 |

```sh
scripts/stand.sh up|down|status          # увесь стенд
scripts/argocd-webhook.sh on|off|status  # гібрид / чисте опитування
scripts/set-scale.sh work/apps-pull 50   # N копій podinfo (app-01 … app-N), далі commit і push
```

### 3. Запустити вимірювання

```sh
python3 bench/run.py pilot --out results/my-pilot     # короткий пробний прогін
python3 bench/run.py full --out results/my-full       # E1–E4 (кілька діб; --resume продовжує перерваний прогін)
python3 bench/extra.py --out results/my-extra         # E5, E6 і права агентів
```

Збирач ресурсів `sampler.py` запускається автоматично. Щоб не перезаписати опубліковані дані, вказуйте власний
каталог `--out`.

## Ліцензія

- Код (`infra/`, `scripts/`, `apps-template/`, `bench/`) – [MIT](LICENSE).
- Дані, звіти й рисунки (`results/`, `docs/img/`) – [CC BY 4.0](results/LICENSE.md), з посиланням на автора.
- Логотипи на схемах і бейджах – товарні знаки їхніх власників (взято з [Simple Icons](https://simpleicons.org)):
  логотип Git (Jason Long) – CC BY 3.0, логотип Jenkins – CC BY-SA 3.0.
