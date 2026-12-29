const BASE = '/api'

async function req(url, options = {}) {
  const res = await fetch(`${BASE}${url}`, options)
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }))
    throw new Error(err.detail || 'Terjadi kesalahan pada server')
  }
  return res.json()
}

export const api = {
  getCourses: () => req('/courses'),
  createCourse: (data) =>
    req('/courses', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    }),
  getAssignments: (courseId) =>
    req(courseId ? `/assignments?course_id=${courseId}` : '/assignments'),
  createAssignment: (data) =>
    req('/assignments', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    }),
  getSubmissions: (assignmentId) => req(`/assignments/${assignmentId}/submissions`),
  uploadSubmissions: (assignmentId, files, isLate = false) => {
    const fd = new FormData()
    files.forEach((f) => fd.append('files', f))
    fd.append('is_late', String(isLate))
    return req(`/assignments/${assignmentId}/upload`, { method: 'POST', body: fd })
  },
  uploadSapZip: (courseId, files, isLate = false) => {
    const fd = new FormData()
    files.forEach((f) => fd.append('files', f))
    fd.append('is_late', String(isLate))
    return req(`/courses/${courseId}/sap/upload-zip`, { method: 'POST', body: fd })
  },
  gradeSubmission: (submissionId, expectedIdentity = '') => {
    const qs = expectedIdentity
      ? `?expected_identity=${encodeURIComponent(expectedIdentity)}`
      : ''
    return req(`/submissions/${submissionId}/grade${qs}`, { method: 'POST' })
  },
  reviewSubmission: (submissionId, payload) =>
    req(`/submissions/${submissionId}/review`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
    
  pageImageUrl: (submissionId, pageNum) => `/api/submissions/${submissionId}/pages/${pageNum}`,
  exportUrl: (assignmentId) => `/api/assignments/${assignmentId}/export`,
  exportSapStudentUrl: (courseId, nim) =>
    `/api/courses/${courseId}/sap/export-student/${encodeURIComponent(nim)}`,
  exportSapAllStudentsUrl: (courseId) =>
    `/api/courses/${courseId}/sap/export-all-students`,
  getSubmissionCode: (submissionId) => req(`/submissions/${submissionId}/code`),

  updateAssignment: (assignmentId, data) =>
    req(`/assignments/${assignmentId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    }),
  deleteAssignment: (assignmentId) =>
    req(`/assignments/${assignmentId}`, { method: 'DELETE' }),
  deleteSubmission: (submissionId) =>
    req(`/submissions/${submissionId}`, { method: 'DELETE' }),

  getSapTemplates: () => req('/sap/templates'),
  getSapTemplate: (templateKey) =>
    req(`/sap/templates/${encodeURIComponent(templateKey)}`),
}