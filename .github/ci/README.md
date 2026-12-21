# GT backend checks

[GT backend checks](../workflows/gt-checks.yml) runs on pushes and pull requests
to `dev` and `main` in `gt-ospo/gt-dare-backend`. You can also select either branch
under **Actions → GT backend checks → Run workflow**.

Use `dev` for development on 5173 and `main` for production on 8080 with staff
administration on 5174. Keep `dev-upstream` for contributions to CMU. Before creating
`dev`, merge the workflow guards into GT `main` in both application repositories.
The inherited SSH deployment jobs run only in CMU's repository.

A passing check records the backend revision for review with the corresponding
frontend revision. The [GT deployment repository](https://github.com/gt-ospo/gt-dare-deploy)
coordinates releases of the pair. These backend checks have read-only access
and never publish an image, connect to the GT VM or migrate a live database.

## Run the checks locally

Run these commands from a clean checkout with Docker and Ruby available.

```bash
ruby scripts/check-deploy-guards.rb
bash .github/ci/build-backend.sh gt-backend-check
bash .github/ci/check-backend.sh gt-backend-check
```

The build uses Python 3.13 and CPU wheels, checks document-processing libraries
and caches both tokenizer vocabularies. It needs network access for dependencies.

Django then runs with temporary PostgreSQL 16, pgvector and Redis on an isolated
loopback interface, with in-memory mail and synthetic credentials. It checks for
missing migrations, applies migrations to an empty database, verifies the migration
plan is complete and runs the full suite. This includes signup, session renewal,
wallet charges, SPIN, document search, folders and workflows. The containers
publish no ports. Use separate release checks for upgrades from existing data,
mail delivery and live model responses.
