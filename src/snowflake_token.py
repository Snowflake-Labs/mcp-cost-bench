"""Print a 55-minute key-pair JWT for the benchmark's read-only Snowflake user."""
import base64, hashlib, os, time
from pathlib import Path
import jwt
from cryptography.hazmat.primitives import serialization

account = os.environ["SNOWFLAKE_ACCOUNT"].upper()
user = os.environ.get("MCPBENCH_USER", "MCPBENCH_SVC")
key = serialization.load_pem_private_key(Path(os.environ.get("MCPBENCH_KEY", Path.home() / ".mcpbench/rsa_key.p8")).read_bytes(), None)
pub = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
fp = "SHA256:" + base64.b64encode(hashlib.sha256(pub).digest()).decode()
now = int(time.time())
print(jwt.encode({"iss": f"{account}.{user}.{fp}", "sub": f"{account}.{user}", "iat": now, "exp": now + 3300}, key, algorithm="RS256"))
