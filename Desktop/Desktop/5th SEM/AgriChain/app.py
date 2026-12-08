
from flask import Flask, render_template, request, jsonify, send_file
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import qrcode
import io
import uuid
import os
from datetime import datetime

app = Flask(__name__)

DATABASE = Path(__file__).resolve().parent / "agrichain.db"

STAGES = [
    "Collection Center",
    "Distributor",
    "Retailer",
    "Customer"
]


# ---------------- DATABASE CONNECTION ----------------

@contextmanager
def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row

    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------- CREATE DATABASE ----------------

def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS products (
                product_id TEXT PRIMARY KEY,
                farmer_name TEXT NOT NULL,
                product_name TEXT NOT NULL,
                quantity TEXT NOT NULL,
                harvest_date TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS tracking (
                tracking_id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id TEXT NOT NULL,
                stage TEXT NOT NULL,
                person_name TEXT,
                location TEXT,
                notes TEXT,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(product_id)
                    REFERENCES products(product_id)
            )
        """)


# ---------------- WEB PAGES ----------------

@app.route("/")
def home():
    return render_template("farmer.html")


@app.route("/farmer")
def farmer_page():
    return render_template("farmer.html")


@app.route("/customer")
def customer_page():
    return render_template("customer.html")


@app.route("/track/<product_id>")
def track_page(product_id):
    with get_db() as conn:
        product = conn.execute(
            "SELECT * FROM products WHERE product_id = ?",
            (product_id.upper(),)
        ).fetchone()

        if product is None:
            return "Product not found.", 404

        journey = conn.execute("""
            SELECT * FROM tracking
            WHERE product_id = ?
            ORDER BY tracking_id ASC
        """, (product_id.upper(),)).fetchall()

    return render_template(
        "track.html",
        product=product,
        journey=journey
    )


# ---------------- ADD NEW PRODUCT ----------------

@app.route("/add_product", methods=["POST"])
def add_product():
    data = request.get_json(silent=True) or {}

    farmer_name = str(data.get("farmerName", "")).strip()
    product_name = str(data.get("productName", "")).strip()
    quantity = str(data.get("quantity", "")).strip()
    harvest_date = str(data.get("harvestDate", "")).strip()

    if not all([farmer_name, product_name, quantity, harvest_date]):
        return jsonify({"error": "Please fill all fields."}), 400

    product_id = "AGR-" + uuid.uuid4().hex[:8].upper()
    now = datetime.now().strftime("%d-%m-%Y %I:%M %p")

    try:
        with get_db() as conn:
            conn.execute("""
                INSERT INTO products
                (product_id, farmer_name, product_name,
                 quantity, harvest_date, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                product_id,
                farmer_name,
                product_name,
                quantity,
                harvest_date,
                now
            ))

            conn.execute("""
                INSERT INTO tracking
                (product_id, stage, person_name, location,
                 notes, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                product_id,
                "Farm",
                farmer_name,
                "Farm",
                "Product registered by farmer",
                now
            ))

        return jsonify({
            "message": "Product added successfully!",
            "product_id": product_id
        }), 201

    except sqlite3.Error:
        app.logger.exception("Could not add product")
        return jsonify({"error": "Database error while adding product."}), 500


# ---------------- UPDATE PRODUCT JOURNEY ----------------

@app.route("/update_stage", methods=["POST"])
def update_stage():
    data = request.get_json(silent=True) or {}

    product_id = str(data.get("productId", "")).strip().upper()
    stage = str(data.get("stage", "")).strip()
    person_name = str(data.get("personName", "")).strip()
    location = str(data.get("location", "")).strip()
    notes = str(data.get("notes", "")).strip()

    if not product_id or not stage:
        return jsonify({
            "error": "Product ID and stage are required."
        }), 400

    if stage not in STAGES:
        return jsonify({"error": "Invalid journey stage."}), 400

    now = datetime.now().strftime("%d-%m-%Y %I:%M %p")

    with get_db() as conn:
        product = conn.execute(
            "SELECT product_id FROM products WHERE product_id = ?",
            (product_id,)
        ).fetchone()

        if product is None:
            return jsonify({"error": "Product ID not found."}), 404

        conn.execute("""
            INSERT INTO tracking
            (product_id, stage, person_name, location,
             notes, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            product_id,
            stage,
            person_name,
            location,
            notes,
            now
        ))

    return jsonify({"message": "Product journey updated successfully!"})


# ---------------- GET ALL PRODUCTS ----------------

@app.route("/products")
def get_products():
    with get_db() as conn:
        rows = conn.execute("""
            SELECT p.*,
                (SELECT stage FROM tracking
                 WHERE product_id = p.product_id
                 ORDER BY tracking_id DESC LIMIT 1) AS current_stage
            FROM products p
            ORDER BY created_at DESC
        """).fetchall()

    return jsonify([dict(row) for row in rows])


# ---------------- CUSTOMER PRODUCT SEARCH ----------------

@app.route("/product/<product_id>")
def get_product(product_id):
    product_id = product_id.strip().upper()

    with get_db() as conn:
        product = conn.execute(
            "SELECT * FROM products WHERE product_id = ?",
            (product_id,)
        ).fetchone()

        if product is None:
            return jsonify({"error": "Product not found."}), 404

        journey = conn.execute("""
            SELECT stage, person_name, location, notes, updated_at
            FROM tracking
            WHERE product_id = ?
            ORDER BY tracking_id ASC
        """, (product_id,)).fetchall()

    return jsonify({
        "product": dict(product),
        "journey": [dict(row) for row in journey]
    })


# ---------------- GENERATE QR CODE ----------------

@app.route("/qr/<product_id>")
def generate_qr(product_id):
    product_id = product_id.strip().upper()

    with get_db() as conn:
        product = conn.execute(
            "SELECT product_id FROM products WHERE product_id = ?",
            (product_id,)
        ).fetchone()

    if product is None:
        return jsonify({"error": "Product not found."}), 404

    # Uses the address through which the farmer opened this website.
    tracking_url = "https://agrichain-project.onrender.com/track/" + product_id

    qr = qrcode.make(tracking_url)

    image_data = io.BytesIO()
    qr.save(image_data, format="PNG")
    image_data.seek(0)

    return send_file(image_data, mimetype="image/png")


# ---------------- DELETE ONE PRODUCT ----------------

@app.route("/delete_product/<product_id>", methods=["DELETE"])
def delete_product(product_id):
    product_id = product_id.strip().upper()

    with get_db() as conn:
        product = conn.execute(
            "SELECT product_id FROM products WHERE product_id = ?",
            (product_id,)
        ).fetchone()

        if product is None:
            return jsonify({"error": "Product not found."}), 404

        conn.execute(
            "DELETE FROM tracking WHERE product_id = ?",
            (product_id,)
        )

        conn.execute(
            "DELETE FROM products WHERE product_id = ?",
            (product_id,)
        )

    return jsonify({"message": "Product and tracking history deleted."})


# ---------------- CLEAR ALL PRODUCTS ----------------

@app.route("/clear_all", methods=["DELETE"])
def clear_all():
    with get_db() as conn:
        conn.execute("DELETE FROM tracking")
        conn.execute("DELETE FROM products")

    return jsonify({"message": "All products and tracking records have been cleared."})



# ---------------- START APPLICATION ----------------

# Initialize database for both local execution and Render
init_db()

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5001)),
        debug=False
    )
