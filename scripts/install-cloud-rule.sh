#!/usr/bin/env bash
set -euo pipefail

if [ $# -lt 2 ]; then
  echo "Uso: $0 <repo_path> <base_branch> [repo_slug]" >&2
  exit 2
fi

REPO_PATH="$1"
BASE_BRANCH="$2"
REPO_SLUG="${3:-}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLUGIN_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
RULE_SRC="$PLUGIN_ROOT/cloud/AGENTS-malha.md"

if [ ! -f "$RULE_SRC" ]; then
  echo "Regra fonte nao encontrada: $RULE_SRC" >&2
  exit 1
fi

REPO_NAME="$(basename "$REPO_PATH" | tr -cd 'a-zA-Z0-9._-')"
BRANCH_NAME="chore/agents-malha-nuvem"
WORK_DIR=""
USE_WORKTREE=0

cleanup() {
  if [ "$USE_WORKTREE" -eq 1 ] && [ -n "$WORK_DIR" ]; then
    git -C "$REPO_PATH" worktree remove --force "$WORK_DIR" >/dev/null 2>&1 || rm -rf "$WORK_DIR"
    git -C "$REPO_PATH" branch -D "$BRANCH_NAME" >/dev/null 2>&1 || true
  elif [ -n "$WORK_DIR" ] && [ -d "$WORK_DIR" ]; then
    rm -rf "$WORK_DIR"
  fi
}
trap cleanup EXIT

if [ -d "$REPO_PATH/.git" ]; then
  USE_WORKTREE=1
  WORK_DIR="/tmp/agents-malha-${REPO_NAME}-$$"
  git -C "$REPO_PATH" fetch origin "$BASE_BRANCH" --quiet
  if git -C "$REPO_PATH" show-ref --verify --quiet "refs/heads/$BRANCH_NAME"; then
    git -C "$REPO_PATH" branch -D "$BRANCH_NAME" >/dev/null 2>&1 || true
  fi
  git -C "$REPO_PATH" worktree add -b "$BRANCH_NAME" "$WORK_DIR" "origin/$BASE_BRANCH" --quiet
else
  if [ -z "$REPO_SLUG" ]; then
    echo "Repositorio sem .git local e sem repo_slug: $REPO_PATH" >&2
    exit 1
  fi
  WORK_DIR="/tmp/agents-malha-${REPO_NAME}-clone-$$"
  git clone --depth 1 --branch "$BASE_BRANCH" "https://github.com/${REPO_SLUG}.git" "$WORK_DIR" --quiet
  git -C "$WORK_DIR" checkout -b "$BRANCH_NAME" --quiet
fi

mkdir -p "$WORK_DIR/.agents/rules"
cp "$RULE_SRC" "$WORK_DIR/.agents/rules/malha.md"

if git -C "$WORK_DIR" status --porcelain -- .agents/rules/malha.md | grep -q .; then
  git -C "$WORK_DIR" add .agents/rules/malha.md
  git -C "$WORK_DIR" commit -m "chore: regra da malha para sessões na nuvem" --quiet
  git -C "$WORK_DIR" push -f -u origin "$BRANCH_NAME" --quiet

  PR_TITLE="chore: regra da malha para sessões na nuvem"
  PR_BODY="Adiciona \`.agents/rules/malha.md\` para sessões do Antigravity na nuvem (Web) operarem a malha Mesh via HTTPS sem depender do PC local."

  if [ -n "$REPO_SLUG" ]; then
    EXISTING_URL="$(gh pr list -R "$REPO_SLUG" --head "$BRANCH_NAME" --base "$BASE_BRANCH" --state open --json url --jq '.[0].url // ""' 2>/dev/null || true)"
    if [ -n "$EXISTING_URL" ]; then
      echo "$EXISTING_URL"
    else
      gh pr create -R "$REPO_SLUG" --base "$BASE_BRANCH" --head "$BRANCH_NAME" --title "$PR_TITLE" --body "$PR_BODY"
    fi
  else
    EXISTING_URL="$(cd "$WORK_DIR" && gh pr list --head "$BRANCH_NAME" --base "$BASE_BRANCH" --state open --json url --jq '.[0].url // ""' 2>/dev/null || true)"
    if [ -n "$EXISTING_URL" ]; then
      echo "$EXISTING_URL"
    else
      (cd "$WORK_DIR" && gh pr create --base "$BASE_BRANCH" --head "$BRANCH_NAME" --title "$PR_TITLE" --body "$PR_BODY")
    fi
  fi
else
  echo "UP_TO_DATE"
fi
