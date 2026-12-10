# AWS deploy (next pass)

Planned shape: API container on ECS Fargate (image from the root Dockerfile), RDS Postgres,
S3 for workspaces/releases (replacing local folders), Secrets Manager for ANTHROPIC_API_KEY and
APPROVAL_TOKEN, and approved releases published to S3 + CloudFront. Infra as code (CDK or
Terraform) lives here. Nothing deploys without a human approving the deploy request.
