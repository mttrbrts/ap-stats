#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
CUTOFF=$(date -v-24m +%Y-%m-%dT%H:%M:%SZ 2>/dev/null \
  || date -d "24 months ago" --utc +%Y-%m-%dT%H:%M:%SZ)

FORCE=false
LIMIT_REPOS=()

MAX_ATTEMPTS=4
RETRY_DELAY=${RETRY_DELAY:-5}  # seconds before the first retry; doubles each time

# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------
while [[ $# -gt 0 ]]; do
  case "$1" in
    --force)
      FORCE=true
      shift
      ;;
    --repos)
      IFS=',' read -ra LIMIT_REPOS <<< "$2"
      shift 2
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

mkdir -p data/prs

# ---------------------------------------------------------------------------
# Build repo list
# ---------------------------------------------------------------------------
if [[ ${#LIMIT_REPOS[@]} -gt 0 ]]; then
  REPOS=("${LIMIT_REPOS[@]}")
else
  while IFS= read -r line; do REPOS+=("$line"); done < <(jq -r '.[].name' data/repos.json)
fi

# ---------------------------------------------------------------------------
# GraphQL query
# ---------------------------------------------------------------------------
GQL_QUERY=$(cat << 'GRAPHQL'
query($org: String!, $repo: String!, $cursor: String) {
  repository(owner: $org, name: $repo) {
    pullRequests(
      first: 100
      orderBy: { field: CREATED_AT, direction: DESC }
      after: $cursor
    ) {
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        number
        state
        createdAt
        mergedAt
        closedAt
        author { login __typename }
        authorAssociation
        additions
        deletions
        reviews(first: 20) {
          nodes {
            createdAt
            state
            authorAssociation
            author { login __typename }
          }
        }
        comments(first: 20) {
          nodes {
            createdAt
            author { login }
          }
        }
      }
    }
  }
  rateLimit {
    remaining
    resetAt
  }
}
GRAPHQL
)

# fetch_page REPO CURSOR — print one page of PRs, retrying failed requests.
# Returns 1 if every attempt fails.
fetch_page() {
  local repo="$1" cursor="$2" attempt delay="$RETRY_DELAY" response
  for ((attempt = 1; attempt <= MAX_ATTEMPTS; attempt++)); do
    if response=$(gh api graphql \
        -f query="$GQL_QUERY" \
        -f org="accordproject" \
        -f repo="$repo" \
        -F cursor="$cursor") \
      && jq -e '.data.repository.pullRequests.nodes | type == "array"' <<< "$response" > /dev/null 2>&1; then
      printf '%s\n' "$response"
      return 0
    fi
    if ((attempt < MAX_ATTEMPTS)); then
      echo "  Request failed for ${repo} (attempt ${attempt} of ${MAX_ATTEMPTS}), retrying in ${delay}s …" >&2
      sleep "$delay"
      delay=$((delay * 2))
    fi
  done
  return 1
}

# ---------------------------------------------------------------------------
# Fetch PRs per repo
# ---------------------------------------------------------------------------
FAILED_REPOS=()

for REPO in "${REPOS[@]}"; do
  OUT="data/prs/${REPO}.json"

  if [[ "$FORCE" == false && -f "$OUT" ]]; then
    echo "Skipping ${REPO} (already exists, use --force to overwrite)"
    continue
  fi

  echo "Fetching PRs for ${REPO} …"

  TMP_DIR=$(mktemp -d)
  CURSOR="null"
  PAGE=0
  FAILED=false

  while true; do
    PAGE=$((PAGE + 1))

    # A cursor of "null" is sent as a literal null, which asks for the first page
    if ! RESPONSE=$(fetch_page "$REPO" "$CURSOR"); then
      FAILED=true
      break
    fi

    # Extract rate limit remaining
    RATE_REMAINING=$(echo "$RESPONSE" | jq -r '.data.rateLimit.remaining // "unknown"')

    # Extract PR nodes — write to a temp file to avoid argv size limits
    echo "$RESPONSE" | jq '.data.repository.pullRequests.nodes // []' > "${TMP_DIR}/page_${PAGE}.json"
    NODE_COUNT=$(jq 'length' "${TMP_DIR}/page_${PAGE}.json")

    if [[ "$NODE_COUNT" -eq 0 ]]; then
      echo "  Page ${PAGE}: 0 PRs — done"
      rm "${TMP_DIR}/page_${PAGE}.json"
      break
    fi

    # Check oldest PR on this page vs CUTOFF
    OLDEST_DATE=$(jq -r '.[-1].createdAt // "1970-01-01T00:00:00Z"' "${TMP_DIR}/page_${PAGE}.json")

    echo "  Page ${PAGE}: ${NODE_COUNT} PRs (oldest: ${OLDEST_DATE}) | rate limit remaining: ${RATE_REMAINING}"

    HAS_NEXT=$(echo "$RESPONSE" | jq -r '.data.repository.pullRequests.pageInfo.hasNextPage')
    END_CURSOR=$(echo "$RESPONSE" | jq -r '.data.repository.pullRequests.pageInfo.endCursor // "null"')

    # Stop if no more pages or oldest PR is before cutoff
    if [[ "$HAS_NEXT" != "true" ]]; then
      echo "  No more pages."
      break
    fi

    if [[ "$OLDEST_DATE" < "$CUTOFF" ]]; then
      echo "  Oldest PR ${OLDEST_DATE} is before cutoff ${CUTOFF} — stopping pagination."
      break
    fi

    CURSOR="$END_CURSOR"
  done

  # Never save part of a repo: some pages without the rest would look like complete data
  if [[ "$FAILED" == true ]]; then
    rm -rf "$TMP_DIR"
    FAILED_REPOS+=("$REPO")
    if [[ -f "$OUT" ]]; then
      echo "  Error: page ${PAGE} of ${REPO} failed ${MAX_ATTEMPTS} times; kept the existing ${OUT}" >&2
    else
      echo "  Error: page ${PAGE} of ${REPO} failed ${MAX_ATTEMPTS} times; nothing saved" >&2
    fi
    continue
  fi

  # Merge all page files (reads from files, not argv — no size limit), then replace the
  # output in one step so an interrupted run can't leave it half-written
  if compgen -G "${TMP_DIR}/page_*.json" > /dev/null 2>&1; then
    jq -s 'add // []' "${TMP_DIR}"/page_*.json > "${TMP_DIR}/merged.json"
  else
    echo "[]" > "${TMP_DIR}/merged.json"
  fi
  mv "${TMP_DIR}/merged.json" "$OUT"
  rm -rf "$TMP_DIR"
  echo "  Wrote $(jq 'length' "$OUT") PRs to ${OUT}"
done

if ((${#FAILED_REPOS[@]} > 0)); then
  FAILED_LIST=$(IFS=,; echo "${FAILED_REPOS[*]}")
  echo "Error: could not fetch ${#FAILED_REPOS[@]} repo(s). To retry: bash fetch/02_prs.sh --force --repos ${FAILED_LIST}" >&2
  exit 1
fi

echo "Done."
