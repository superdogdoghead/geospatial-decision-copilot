# Linux acceptance procedure

The [offline workflow run history](https://github.com/superdogdoghead/geospatial-decision-copilot/actions/workflows/planner-offline.yml) records Linux acceptance by commit SHA. Check the run for the revision you intend to use. The principal Linux requirement is an offline test container with only loopback, plus an actual Streamlit health check in that same isolation. The existing runner probes address resolution, sockets and a child process separately from the Linux network namespace check.

## Run locally with an existing Docker environment

Use Bash from a clean checkout of the exact reviewed candidate. Installing the dependency image can use its package index. Test and app startup run in a separate container with no external network.

```bash
candidate="$(git rev-parse HEAD)"
printf 'Acceptance revision %s\n' "$candidate"
source_dir="$(mktemp -d)"
image_dir="$(mktemp -d)"
git archive --format=tar "$candidate" | tar -xf - -C "$source_dir"
cp "$source_dir/ci/planner-offline.Dockerfile" "$image_dir/Dockerfile"
cp "$source_dir/product_app/requirements.txt" "$source_dir/product_app/requirements-polygon-audit.txt" "$image_dir/"
docker build --pull --tag planner-offline:ci "$image_dir"
docker run --rm --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges --user "$(id -u):$(id -g)" \
    --tmpfs /tmp:rw,nosuid,nodev --env HOME=/tmp \
    --mount "type=bind,src=$source_dir,dst=/work,readonly" \
    --workdir /work planner-offline:ci \
    sh -ec 'python -B -X utf8 ci/run_offline_planner.py --require-network-namespace && python -B -X utf8 ci/check_local_start.py'
```

## Or use a separately authorized GitHub Actions run

The candidate includes [a manual workflow](../.github/workflows/planner-offline.yml). First approve the destination and an authorized push of the reviewed revision. Manual dispatch requires the workflow on that repository's default branch. Dispatch the approved ref and confirm its head SHA before using any run as evidence. Record the link, run ID and full logs. The test job needs no secrets. [GitHub workflow dispatch](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_dispatch)

Accept only a passing exact-SHA run with 21 research and 221 product tests, all 54 Polygon tests exercised, existing numeric/Demo, user-data and Fake Planner Evals passing, frozen research and LF CSV checksums matching, the kernel and child probes passing, and loopback startup confirmed.
