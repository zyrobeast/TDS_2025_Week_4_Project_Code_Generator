#!/bin/bash

if [ $# -ne 2 ]; then
  echo "Usage: $0 <folder-name>"
  exit 1
fi

FOLDER_NAME=$1
COMMIT_MSG=$2

cd "$FOLDER_NAME"
git add .
git commit -m "$COMMIT_MSG"
git remote set-url origin "https://${GITHUB_USER}:${GITHUB_KEY}@github.com/${GITHUB_USER}/${FOLDER_NAME}.git"
git push origin main

