# 原型测试

在仓库根目录运行交互测试:

```sh
node --test app/frontend/docs/tasks/prototype/tests/*.test.cjs
```

存储、迁移和进度对账由生产测试验证. 在 `app/backend` 运行:

```sh
.venv/bin/python -m pytest tests/store tests/tasks tests/workflow/test_task_binding.py
```
