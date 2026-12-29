# 9. Infrastructure as code: AWS SAM

**Options:** SAM; Terraform; CDK.

**Chosen:** SAM.

**Why:** the shortest readable template for Lambda, no separate state file to protect, and one stack to delete. The plain AWS CLI can deploy it, so there is no extra tool to install.

**Trade-off:** AWS only, and Terraform is commonly requested in DevOps roles.
