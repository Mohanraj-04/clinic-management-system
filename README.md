# Clinic Management System

Portfolio-quality clinic appointment and front-desk management platform built with **FastAPI**, **MySQL**, and **React**.

> Currently in **Stage 1**: Backend foundation only.

---

## Backend Setup & Execution

### 1. Navigate to the backend directory

```bash
cd backend
```

### 2. Create and activate the virtual environment

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

Copy `.env.example` to `.env` (if not already present) and fill in your local MySQL credentials:

```bash
cp .env.example .env
```

Update `backend/.env`:

```env
APP_NAME=Clinic Management System API
APP_ENV=development
APP_DEBUG=true

DB_HOST=127.0.0.1
DB_PORT=3306
DB_USER=your_mysql_user
DB_PASSWORD=your_mysql_password
DB_NAME=clinic_db
```

Make sure the target MySQL database (e.g., `clinic_db`) exists in your local MySQL server:

```sql
CREATE DATABASE IF NOT EXISTS clinic_db;
```

### 5. Run the FastAPI development server

From the `backend/` directory (with `.venv` activated):

```bash
uvicorn app.main:app --reload
```

The API will be available at `http://127.0.0.1:8000` and interactive Swagger docs at `http://127.0.0.1:8000/docs`.

### 6. Test the health endpoint & MySQL connectivity

* **API liveness check:**
  ```bash
  curl http://127.0.0.1:8000/api/v1/health
  ```
* **MySQL connectivity check:**
  ```bash
  curl http://127.0.0.1:8000/api/v1/health/db
  ```
  Or run the database check helper directly from `backend/`:
  ```bash
  python -c "from app.db.session import check_db_connection; print(check_db_connection())"
  ```

### 7. Run automated tests

From the `backend/` directory:

```bash
pytest
```
