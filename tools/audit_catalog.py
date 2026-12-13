"""Build a conservative, evidence-linked matrix from the supplied specification.

No HTTP requests, remote execution, secrets or vendor source are used here.
Each reference stays traceable; normalized_function merges obvious duplicate labels.
"""
import argparse
import collections
import csv
import hashlib
import io
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

UI = {
    'email accounts': 'حسابات البريد', 'address importer': 'استيراد العناوين',
    'autoresponders': 'الردود التلقائية', 'boxtrapper': 'BoxTrapper',
    'calendars and contacts configuration': 'التقويم وجهات الاتصال',
    'default address': 'العنوان الافتراضي', 'email deliverability': 'قابلية تسليم البريد',
    'email disk usage': 'استخدام قرص البريد', 'email filters': 'مرشحات البريد',
    'email routing': 'توجيه البريد', 'forwarders': 'توجيه البريد',
    'global email filters': 'مرشحات البريد العامة', 'mailing lists': 'القوائم البريدية',
    'spam filters': 'مكافحة البريد المزعج', 'track delivery': 'تتبع التسليم',
    'encryption': 'تشفير البريد', 'directory privacy': 'خصوصية المجلدات',
    'disk usage': 'استخدام القرص', 'ftp accounts': 'حسابات FTP',
    'git� version control': 'إدارة Git', 'git™ version control': 'إدارة Git',
    'images': 'الصور', 'web disk': 'Web Disk', 'backup wizard': 'معالج النسخ الاحتياطي',
    'domains': 'إضافة النطاقات', 'dynamic dns': 'DNS الديناميكي',
    'redirects': 'إعادة التوجيه', 'zone editor': 'سجلات DNS',
    'database wizard': 'معالج قواعد البيانات', 'manage my databases': 'إدارة قواعد البيانات',
    'mysql® databases': 'إدارة قواعد البيانات', 'mysql databases': 'إدارة قواعد البيانات',
    'remote database access': 'الوصول البعيد لقواعد البيانات', 'phpmyadmin': 'phpMyAdmin',
    'analog stats': 'Analog Stats', 'awstats': 'Awstats', 'bandwidth': 'استهلاك نقل البيانات',
    'errors': 'سجل أخطاء الموقع', 'metrics editor': 'محرر المقاييس',
    'raw access': 'سجلات الوصول', 'resource usage': 'استخدام الموارد',
    'visitors': 'الزوار', 'webalizer': 'Webalizer', 'webalizer ftp': 'Webalizer FTP',
    'hotlink protection': 'حماية الروابط المباشرة', 'ip blocker': 'حظر عناوين IP',
    'leech protection': 'حماية كلمات المرور', 'manage api tokens': 'رموز API',
    'modsecurity': 'ModSecurity', 'ssh access': 'الوصول عبر SSH',
    'ssl/tls': 'شهادات SSL', 'ssl/tls status': 'شهادات SSL',
    'two-factor authentication': 'المصادقة الثنائية',
    'application manager': 'مدير التطبيقات', 'multiphp ini editor': 'إعدادات PHP',
    'multiphp manager': 'إصدارات PHP', 'optimize website': 'تحسين الموقع',
    'perl modules': 'وحدات Perl', 'php pear packages': 'حزم PHP PEAR',
    'rubygems': 'RubyGems', 'apache handlers': 'معالجات Apache',
    'cron jobs': 'Cron Jobs', 'error pages': 'صفحات الخطأ', 'indexes': 'الفهارس',
    'mime types': 'أنواع MIME', 'track dns': 'تتبع DNS',
    'manage team': 'إدارة الفريق', 'account preferences': 'تفضيلات الحساب',
    'change language': 'تغيير اللغة', 'contact information': 'معلومات الاتصال',
    'password & security': 'كلمة المرور والأمان', 'user manager': 'مدير المستخدمين',
}

PARTIAL = {
    'VP-02-002': ('نسخ ملفات محلي وتنزيل ZIP', 'backup', 'test_files_backups_and_suspension',
                  'ZIP فعلي فقط؛ لا manifest أو restore حساب أو jobs أو جدولة أو تشفير.'),
    'VP-02-006': ('استعادة ملفات الحساب', 'restore_file_revision', 'test_restore_preview_confirmation_and_reversible_result',
                  'استعادة إصدار ملف نصي محلي فقط؛ ليست استعادة مجلد أو حساب أو أرشيف ZIP.'),
    'VP-02-007': ('إدارة ملفات الحساب', 'save_file', 'test_two_concurrent_editors_cannot_overwrite',
                  'قراءة/حفظ نص وإصدارات وتعارض وتعافٍ؛ دون upload/delete/move/chmod/حصص أو عزل OS.'),
    'VP-04-003': ('واجهة حساب الاستضافة', 'overview', 'test_rbac_and_csrf',
                  'هيكل Vpanel وملكية API وبحث؛ ليس parity لجميع الواجهات أو الخدمات.'),
    'VH-11-001': ('قائمة الحسابات', 'overview', 'test_rbac_and_csrf',
                  'قائمة المساحات المحلية فقط؛ لا استعلام مستخدمي Unix أو قياس استضافة فعلية.'),
    'VH-12-002': ('إنشاء حساب استضافة', 'create_account', 'test_files_backups_and_suspension',
                  'إنشاء مجلد وسجل SQLite؛ لا provisioning لنظام أو خدمة ويب أو DNS/DB/mail.'),
    'VH-12-006': ('تعليق حساب استضافة', 'change_status', 'test_files_backups_and_suspension',
                  'يحظر كتابة ملفات المساحة فقط؛ لا تعليق ويب أو بريد أو خدمات نظام.'),
    'VH-17-002': ('واجهة إدارة الخادم', 'overview', 'test_rbac_and_csrf',
                  'هيكل VHM محلي. دليل API للعزل لا يعد اختبار توافق كامل للواجهة المرجعية.'),
}

DEPENDENCIES = {
    'VP-01': 'MTA/IMAP وملكية نطاق وDKIM وحصص واختبارات إرسال واستقبال',
    'VP-02': 'عزل ملفات/UID، حصص، تخزين، وworker للعمليات الطويلة',
    'VP-03': 'vhost وDNS وملكية نطاق وPHP/TLS',
    'VP-04': 'capability inventory وRBAC وحالة خدمات حقيقية',
    'VP-05': 'database engine مع مستخدمين ومنح معزولة',
    'VP-06': 'adapter محدود للويب/cron وعمليات موثقة',
    'VP-07': 'telemetry وسجلات مقيدة بمالك الحساب',
    'VP-08': 'هوية ومستخدمون مفوضون وسياسة تغيير وإلغاء جلسات',
    'VP-09': 'عزل وMFA وTLS وfirewall capabilities',
    'VP-10': 'runtimes ومنفذ معزول وتكاملات مرخصة عند الحاجة',
}


def anchor(relative, text):
    lines = (ROOT / relative).read_text(encoding='utf-8-sig').splitlines()
    for number, line in enumerate(lines, 1):
        if text in line:
            return relative + ':' + str(number)
    raise ValueError(f'Missing evidence anchor: {relative} {text}')


def parse_spec(text):
    matches = list(re.finditer(r'^### ((?:VP|VH)-\d{2}-\d{3}) (.+)$', text, re.M))
    if len({match[1] for match in matches}) != len(matches):
        raise ValueError('Duplicate specification IDs')
    result = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else text.find('# سجل المصادر', match.end())
        block = text[match.end():end if end > 0 else len(text)]
        source = re.search(r'^المصدر:\s*(https://\S+)', block, re.M)
        if not source:
            raise ValueError('Missing source URL for ' + match[1])
        result.append((match[1], match[2].strip(), source[1], text.count('\n', 0, match.start()) + 1))
    return result


def build(source):
    raw = source.read_bytes()
    text = raw.decode('utf-8-sig')
    rows = []
    catalog = parse_spec(text)
    for reference, title, url, source_line in catalog:
        group = reference[:5]
        normalized = re.sub(r' for (?:cPanel|WHM)$', '', title)
        row = {'reference_id': reference, 'normalized_function': normalized, 'reference_title': title,
               'documentation_url': url, 'source_line': source_line, 'status': 'غير موجود',
               'evidence': 'PROJECT_AUDIT.md؛ جرد routes/adapters؛ لا endpoint أو خدمة مكافئة مثبتة',
               'dependency': DEPENDENCIES.get(group, 'عقدة Linux وخدمات فعلية وRBAC/jobs/observed state'),
               'risk': 'عالٍ', 'phase': 'P1', 'limits': 'غير منفذ؛ لا إعلان توافق أو دعم إنتاج.',
               'source_verification': 'supplied_spec_not_live_verified',
               'audit_scope': 'core_001_002_pre_merge_antigravity_modules_not_reviewed',
               'current_change': 'لا تغيير وظيفي في هذه الجولة'}
        if group in ['VP-02', 'VP-03', 'VP-05', 'VP-09', 'VH-11', 'VH-12', 'VH-13', 'VH-18', 'VH-21']:
            row['phase'] = 'P0'
        elif group in ['VH-19', 'VH-20', 'VH-22', 'VH-29', 'VH-30', 'VH-43']:
            row['phase'] = 'P2'
        if reference.startswith('VH-32-'):
            row.update(status='غير منطبق', normalized_function='مرجع صيانة/ترحيل خاص بـcPanel: ' + normalized,
                       phase='Legacy/reference', limits='المسار المرجعي ليس أمر تشغيل لهذا البديل؛ القدرات العامة تتتبع في موارد الخدمات المقابلة.')
        elif title.casefold() in UI and reference.startswith('VP-'):
            row.update(status='واجهة فقط', evidence=anchor('web/consoles.js', UI[title.casefold()]),
                       limits='مدخل كتالوج موسوم قيد التطوير؛ لا adapter فعلي، ولا يكفي إشعار الواجهة كدليل تنفيذ.')
        if reference in PARTIAL:
            name, function, test, limits = PARTIAL[reference]
            test_file = 'tests/test_file_history.py' if test.startswith(('test_two_', 'test_restore_preview')) else 'tests/test_workflow.py'
            row.update(normalized_function=name, status='جزئي', limits=limits,
                       evidence=anchor('panel/app.py', 'def ' + function + '(') + '; ' + anchor(test_file, 'def ' + test + '('))
        if reference in ['VP-02-006', 'VP-02-007']:
            row['current_change'] = 'منع تعارض المحررين وإصدارات خاصة ومعاينة/تأكيد استعادة وتعويض وتعافٍ واختبارات'
            row['evidence'] += '; ' + anchor('panel/file_history.py', 'def apply_change(')
        if reference in ['VP-09-012', 'VH-33-020']:
            row.update(normalized_function='المصادقة الثنائية لحساب دخول اللوحة', status='جزئي', phase='P0',
                       evidence=anchor('panel/auth_security.py', 'def mfa_setup(') + '; ' + anchor('panel/auth_security.py', 'def verify_login(')
                       + '; ' + anchor('tests/test_auth_security.py', 'def test_password_alone_never_issues_mfa_session('),
                       dependency='PyOTP وcryptography ومفتاح خاص وHTTPS/ساعة موثوقة عند النشر',
                       limits='TOTP وإثبات قبل التفعيل ورموز أحادية وتدوير/إلغاء جلسات؛ دون WebAuthn أو استرداد root أو فرض إداري شامل.',
                       current_change='P0-A: MFA والجلسات منفذة ومختبرة في المصدر؛ الخادم المشترك لا يعاد تشغيله قبل نقطة الدمج')
        if reference == 'VH-38-007':
            row['normalized_function'] = 'Manage Databases'
        rows.append(row)
    output = io.StringIO(newline='')
    writer = csv.DictWriter(output, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return rows, output.getvalue(), hashlib.sha256(raw).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('specification', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    rows, text, sha = build(args.specification)
    destination = ROOT / 'FEATURE_PARITY.csv'
    if args.check:
        if destination.read_text(encoding='utf-8-sig') != text:
            raise SystemExit('Matrix differs from current evidence; regenerate it.')
        if json.loads((ROOT / 'SPEC_BASELINE.json').read_text())['sha256'] != sha:
            raise SystemExit('Specification hash differs from the recorded baseline.')
    else:
        destination.write_text(text, encoding='utf-8-sig', newline='')
        (ROOT / 'SPEC_BASELINE.json').write_text(json.dumps({
            'date': '2026-11-21', 'source_name': args.specification.name,
            'sha256': sha, 'catalog_entries': len(rows), 'unique_ids': len({r['reference_id'] for r in rows}),
            'scope': 'core app migrations 001/002 before Antigravity merge; isolated 003+ modules not reviewed; no live service parity claim',
        }, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'rows': len(rows), 'status_counts': dict(collections.Counter(r['status'] for r in rows)),
                      'source_sha256': sha, 'mode': 'checked' if args.check else 'written'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
