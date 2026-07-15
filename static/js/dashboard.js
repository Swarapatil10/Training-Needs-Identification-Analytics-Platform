function getCookie(name) {
    const value = `; ${document.cookie}`;
    const parts = value.split(`; ${name}=`);
    if (parts.length === 2) return parts.pop().split(';').shift();
}

function ajaxPost(url, data) {
    return fetch(url, {
        method: 'POST',
        headers: {
            'X-CSRFToken': getCookie('csrftoken'),
            'Accept': 'application/json',
        },
        body: data ? JSON.stringify(data) : null
    }).then(r => r.json());
}

function deleteReport(id) {
    if (!confirm('Delete this batch?')) return;
    ajaxPost(`/delete-report/${id}/`, {}).then(res => {
        if (res.success) location.reload();
        else alert('Delete failed');
    }).catch(e => alert('Delete failed'));
}

function downloadBatchCsv(id) {
    window.location.href = `/export/batch/${id}/csv/`;
}

function exportEmployeesCsv() {
    window.location.href = '/export/employees/csv/';
}

function exportTrainingCsv(id) {
    window.location.href = `/export/training/${id}/csv/`;
}
