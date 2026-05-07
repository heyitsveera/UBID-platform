# run.py — Start the UBID Platform server
from database import init_db
from auth import init_auth_db
from api import app

if __name__ == "__main__":
    init_db()
    init_auth_db()
    print("=" * 52)
    print("  UBID Platform — Karnataka Commerce & Industry")
    print("=" * 52)
    print("  http://localhost:8000        → App")
    print("  http://localhost:8000/login  → Login page")
    print()
    print("  Default accounts:")
    print("  admin@karnataka.gov.in    / Admin@1234")
    print("  reviewer@karnataka.gov.in / Review@1234")
    print("  viewer@karnataka.gov.in   / Viewer@1234")
    print("=" * 52)
    app.run(host="0.0.0.0", port=8000, debug=False)
