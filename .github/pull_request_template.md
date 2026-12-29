## Summary

- <!-- Briefly describe the change and its impact. -->

## How to Test

<!-- List any manual setup or actions needed before running checks. -->

```bash
docker compose exec web python manage.py check
docker compose exec web python manage.py test
docker compose exec web pre-commit run --all-files
```

<!-- State the expected results and any checks that were not run. -->
