css_overrides = """
/* --- CREATIVE UI OVERRIDES --- */
.dashboard-card, .analytics-card, .card-box, .card {
    border-radius: 20px !important;
    border: 1px solid rgba(255, 255, 255, 0.8) !important;
    background: rgba(255, 255, 255, 0.95) !important;
    backdrop-filter: blur(10px) !important;
    box-shadow: 0 10px 30px rgba(15, 23, 42, 0.04) !important;
    transition: all 0.4s cubic-bezier(0.175, 0.885, 0.32, 1.275) !important;
}

.dashboard-card:hover, .analytics-card:hover, .card-box:hover {
    transform: translateY(-6px) !important;
    box-shadow: 0 20px 40px rgba(15, 23, 42, 0.08) !important;
    border-color: rgba(148, 163, 184, 0.3) !important;
}

.dashboard-icon {
    width: 52px !important;
    height: 52px !important;
    border-radius: 14px !important;
    display: flex !important;
    align-items: center !important;
    justify-content: center !important;
    font-size: 1.5rem !important;
    box-shadow: 0 8px 16px rgba(0,0,0,0.1) !important;
    transition: all 0.3s ease !important;
}

.dashboard-card:hover .dashboard-icon {
    transform: scale(1.1) rotate(5deg) !important;
}

/* Beautiful Gradients for Dashboard Icons */
.dashboard-icon.bg-primary { background: linear-gradient(135deg, #4f46e5 0%, #3b82f6 100%) !important; }
.dashboard-icon.bg-success { background: linear-gradient(135deg, #10b981 0%, #059669 100%) !important; }
.dashboard-icon.bg-danger { background: linear-gradient(135deg, #ef4444 0%, #dc2626 100%) !important; }
.dashboard-icon.bg-info { background: linear-gradient(135deg, #0ea5e9 0%, #0284c7 100%) !important; }
.dashboard-icon.bg-warning { background: linear-gradient(135deg, #f59e0b 0%, #d97706 100%) !important; }
.dashboard-icon.bg-secondary { background: linear-gradient(135deg, #64748b 0%, #475569 100%) !important; }

body {
    background: linear-gradient(135deg, #f8fafc 0%, #e2e8f0 100%) !important;
}

.topbar {
    background: rgba(255, 255, 255, 0.85) !important;
    backdrop-filter: blur(12px) !important;
    border-bottom: 1px solid rgba(226, 232, 240, 0.6) !important;
}

/* Buttons upgrade */
.btn {
    border-radius: 10px !important;
    transition: all 0.3s ease !important;
    font-weight: 500 !important;
}

.btn:hover {
    transform: translateY(-2px) !important;
    box-shadow: 0 4px 12px rgba(0,0,0,0.1) !important;
}
"""

f = r'c:\Users\ASUS\Downloads\TNI-final-main\TNI-final-main\static\css\style.css'
c = open(f, 'r', encoding='utf-8').read()
if 'CREATIVE UI OVERRIDES' not in c:
    open(f, 'a', encoding='utf-8').write('\n\n' + css_overrides)
    print("Added UI Overrides")
else:
    print("Overrides already exist")
