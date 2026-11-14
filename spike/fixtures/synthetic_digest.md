# Digest (synthetic, M0 spike)
project: demo-api   session: synthetic-0001

USER: The ECS service keeps restarting, tasks fail health checks. Fix it.
ASSISTANT: Checking task logs and the target group health check.
TOOL Bash: aws ecs describe-tasks ... -> stoppedReason: "Task failed ELB health checks"
TOOL Bash: curl localhost:8000/health inside container -> 200 OK
ASSISTANT: The app answers locally. Checking how uvicorn is started.
TOOL Read Dockerfile -> CMD ["uvicorn", "app.main:app", "--port", "8000"]
ASSISTANT: uvicorn defaults to --host 127.0.0.1, so the ALB cannot reach it through the task ENI.
TOOL Edit Dockerfile -> CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
TOOL Bash: deploy -> service stable, 2/2 healthy
USER: Why did it work locally with docker run -p?
ASSISTANT: Docker Desktop port publishing forwards into the container namespace; with awsvpc networking the ALB connects to the ENI IP directly, so a loopback bind is unreachable.
