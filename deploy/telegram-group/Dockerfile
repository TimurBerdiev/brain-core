FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY scripts/telegram_group_bridge.py scripts/telegram_bridge.py scripts/slack_bridge.py scripts/task.py ./scripts/
RUN mkdir /data

EXPOSE 8787
CMD ["sh", "-c", "chown 10001:10001 /data && exec setpriv --reuid=10001 --regid=10001 --clear-groups --no-new-privs python3 scripts/telegram_group_bridge.py --host 0.0.0.0"]
