#!/usr/bin/env bash
set -o errexit

python -m pip install -r requirements.txt

cd DjangoLostandFound
python manage.py migrate --noinput
python manage.py collectstatic --noinput
