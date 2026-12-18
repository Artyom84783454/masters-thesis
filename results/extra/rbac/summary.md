# Права агентів доставлення (дані для STRIDE), знято 22.11.2026

Джерело: `kubectl auth can-i --list --as=system:serviceaccount:<ns>:<sa>`, сирі списки лежать поруч (`*.txt`).

## Push: Jenkins -> ServiceAccount `ci-system/jenkins-deployer` (кластер gitops-push)

| Ресурс | Дієслова |
|---|---|
| namespaces, services, deployments.apps | get list watch create update patch delete |
| secrets, pods/exec, RBAC | **немає** |

- **Тип ролі:** ClusterRole, тобто права діють у всьому кластері; право delete на namespaces дозволяє видалити
  всі простори імен разом із робочими навантаженнями.
- **Де зберігаються облікові дані:** поза кластером, у Jenkins (файловий credential `kubeconfig-push`, довгоживучий токен SA).
- **Вхідний доступ до кластера:** потрібен (API server має бути досяжним з CI).
- **Тригер:** Generic Webhook Trigger, статичний токен `apps-push` в URL, без HMAC-підпису.

## Pull: Argo CD (кластер gitops-pull)

| SA | Права (рівня кластера) |
|---|---|
| argocd-application-controller | **`*.*` усі дієслова + усі nonResourceURLs** (еквівалент cluster-admin) |
| argocd-server | `*.*` get/patch/delete, створення Jobs і Workflows, читання pods/log |
| argocd-repo-server | лише власний namespace |

- **AppProject `default`:** `sourceRepos: *`, `destinations: *`, `clusterResourceWhitelist: */*` (значення чарта за замовчуванням, нічим не обмежене).
- **Де зберігаються облікові дані:** усередині кластера; кластер не відкриває API назовні, Git читається вихідним запитом.
- **Webhook `/api/webhook`:** секрет `webhook.gogs.secret` не задано -> будь-хто, хто досягне NodePort 30080, може викликати оновлення (не зміну стану, але вектор DoS).

## Висновок для STRIDE

- **Push:** права обмежені трьома типами ресурсів, але діють у всьому кластері, включно з видаленням namespaces;
  облікові дані з правом запису зберігаються поза кластером (Spoofing / Elevation через компрометацію CI).
- **Pull:** немає вхідних облікових даних, але агент усередині кластера має права cluster-admin; джерело істини Git
  стає головною ціллю (Tampering через Git = повний контроль над кластером).
- **Обидві моделі:** тригери-вебхуки без підпису; для pull є резерв у вигляді опитування, для push втрачений вебхук
  означає втрачене розгортання (див. E6 ci-down).
- **Що можна посилити:** AppProject з явними sourceRepos/destinations і переліком дозволених ресурсів; `webhook.gogs.secret`;
  для push короткоживучі токени (`kubectl create token --duration`) замість статичного секрету SA і ролі Role
  в цільових просторах імен замість ClusterRole.
