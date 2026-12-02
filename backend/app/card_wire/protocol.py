"""Versioned byte contracts shared with the Java Card applet. No PIN in backend messages."""
import struct
import uuid
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

AID = bytes.fromhex('F052454C5041535301')
PACKAGE_AID = bytes.fromhex('F052454C50415353')
ENROLL_DOMAIN = b'RP/ENROLL/v1\x00'
PROOF_DOMAIN = b'RP/ENROLL-PROOF/v1\x00'
AUTH_DOMAIN = b'RP/AUTH/v1\x00'
AUTH_PROOF_DOMAIN = b'RP/AUTH-PROOF/v1\x00'
ROTATE_DOMAIN = b'RP/ROTATE/v1\x00'
ROTATE_OLD_DOMAIN = b'RP/ROTATE-OLD/v1\x00'
ROTATE_NEW_DOMAIN = b'RP/ROTATE-NEW/v1\x00'
PIN_STATE_DOMAIN = b'RP/PIN-STATE/v1\x00'
PIN_STATE_PROOF_DOMAIN = b'RP/PIN-STATE-PROOF/v1\x00'
PIN_HISTORY_DOMAIN = b'ReleasePass/PINHistory/v1'
MAX_APDU_DATA = 4096
DECISION_DOMAIN = b'ReleasePass/Decision/v1'
CHALLENGE_DOMAIN = b'ReleasePass/Challenge/v1\x00'
SIGNATURE_DOMAIN = b'ReleasePass/CardSignature/v1'
KDF_ENC_DOMAIN = b'ReleasePass/enc/v1'
KDF_MAC_DOMAIN = b'ReleasePass/mac/v1'
KDF_ITERATIONS = 10000
RECEIPT_CAPACITY = 32
CARD_GRANT_DOMAIN = b'RP/CARD-GRANT/v1\x00'
ARCHIVE_DOMAIN = b'RP/ARCHIVE/v1\x00'
GUARDED_COMMANDS = frozenset((0x30, 0x31, 0x40, 0x41, 0x42, 0x43))


def card_grant(info, nonce, instruction, payload, issued_at, key_expires_at, pin_expires_at, *, flags=7, payload_hash=None):
    import hashlib
    from .card_v3 import GUARDED_COMMANDS as V3_COMMANDS
    if len(nonce) != 32 or instruction not in V3_COMMANDS:
        raise ValueError('Invalid card operation')
    return (CARD_GRANT_DOMAIN + uid(info['card_id']) + uid(info['user_id'])
            + int(info['key_version']).to_bytes(2, 'big') + nonce
            + bytes([instruction, flags]) + (payload_hash if payload_hash is not None else hashlib.sha256(payload).digest())
            + struct.pack('>QQQ', issued_at, key_expires_at, pin_expires_at))


def receipt_batch_hash(receipts):
    import hashlib
    digest = hashlib.sha256()
    for raw in receipts:
        digest.update(len(raw).to_bytes(2, 'big'))
        digest.update(raw)
    return digest.digest()


def archive_ticket(info, count, counter, digest):
    if not 1 <= count <= RECEIPT_CAPACITY or len(digest) != 32:
        raise ValueError('Invalid receipt archive')
    return (ARCHIVE_DOMAIN + uid(info['card_id']) + int(info['key_version']).to_bytes(2, 'big')
            + count.to_bytes(2, 'big') + int(counter).to_bytes(8, 'big') + digest)


def rotation_ticket(rotation_id, card_id, user_id, old_version, new_version, old_public_key, nonce):
    import hashlib
    return (ROTATE_DOMAIN + uuid.UUID(rotation_id).bytes + uuid.UUID(card_id).bytes + uuid.UUID(user_id).bytes
            + struct.pack('>HH', old_version, new_version) + hashlib.sha256(old_public_key).digest() + nonce)


def decode_rotation_proof(raw):
    if len(raw) < 3 or raw[0] != 1:
        raise ValueError('Invalid rotation proof')
    length = int.from_bytes(raw[1:3], 'big')
    offset = 3 + length
    if length != len(ROTATE_DOMAIN) + 116 or offset + 66 >= len(raw):
        raise ValueError('Invalid rotation proof length')
    ticket = raw[3:offset]
    point = raw[offset:offset+65]
    offset += 65
    old_length = raw[offset]
    offset += 1
    old_signature = raw[offset:offset+old_length]
    offset += old_length
    if offset >= len(raw):
        raise ValueError('Invalid rotation signature')
    new_length = raw[offset]
    offset += 1
    new_signature = raw[offset:]
    if not 8 <= old_length <= 80 or not 8 <= new_length <= 80 or len(new_signature) != new_length:
        raise ValueError('Invalid rotation signatures')
    return {'ticket_hex': ticket.hex(), 'public_key_hex': point.hex(),
            'old_signature_hex': old_signature.hex(), 'new_signature_hex': new_signature.hex()}

# Canonical ordered u16 tag/u16 length TLV. Integers are unsigned big-endian.
DECISION_FIELDS = (
    ('domain', 'bytes', 23), ('schema_version', 'int', 1), ('action', 'int', 1),
    ('challenge_id', 'uuid', 16), ('approval_id', 'uuid', 16), ('nonce', 'hex', 32),
    ('request_id', 'uuid', 16), ('release_id', 'uuid', 16), ('revision', 'int', 4),
    ('project_id', 'uuid', 16), ('artifact_id', 'uuid', 16), ('package_name', 'text', 255),
    ('version_name', 'text', 64), ('version_code', 'int', 8), ('apk_sha256', 'hex', 32),
    ('apk_size', 'int', 8), ('apk_certificate_sha256', 'hex', 32),
    ('environment_id', 'uuid', 16), ('target_device_id', 'uuid', 16),
    ('requester_id', 'uuid', 16), ('approver_id', 'uuid', 16), ('card_id', 'uuid', 16),
    ('key_version', 'int', 2), ('issued_at', 'int', 8), ('expires_at', 'int', 8),
)
PROFILE_FIELDS = (('display_name', 128), ('employee_code', 64), ('email', 128), ('department', 128))
ACTION_FIELDS = {
    1: (),
    2: (('from_deployment_id', 'uuid', 16), ('reason_hash', 'hex', 32)),
    3: (('approval_to_revoke_id', 'uuid', 16), ('original_descriptor_hash', 'hex', 32), ('reason_hash', 'hex', 32)),
}


def tlv(fields):
    return b''.join(struct.pack('>HH', tag, len(value)) + value for tag, value in fields)


def parse_tlv(data, count):
    offset = 0
    values = []
    for expected_tag in range(1, count + 1):
        if offset + 4 > len(data):
            raise ValueError('Truncated TLV')
        tag, length = struct.unpack_from('>HH', data, offset)
        offset += 4
        if tag != expected_tag or offset + length > len(data):
            raise ValueError('Invalid TLV ordering or length')
        values.append(data[offset:offset + length])
        offset += length
    if offset != len(data):
        raise ValueError('Extra TLV data')
    return values


def encode_profile(profile):
    if 'job_title' in profile:
        from .card_v3 import profile as encode_v3
        return encode_v3(profile)
    if set(profile) - {name for name, _ in PROFILE_FIELDS}:
        raise ValueError('Immutable or unknown profile field')
    values = [(1, b'\x01')]
    for tag, (name, maximum) in enumerate(PROFILE_FIELDS, start=2):
        raw = profile.get(name, '').encode('utf-8')
        if len(raw) > maximum or any(byte < 32 or byte == 127 for byte in raw):
            raise ValueError('Profile text exceeds its byte limit or contains controls')
        values.append((tag, raw))
    encoded = tlv(values)
    if len(encoded) > 512:
        raise ValueError('Profile exceeds 512 bytes')
    return encoded


def decode_profile(data):
    if len(data)>=5 and data[4]==2:
        from .card_v3 import decode_profile as decode_v3
        return decode_v3(data)
    values = parse_tlv(data, 5)
    if values[0] != b'\x01':
        raise ValueError('Unsupported profile schema')
    result = {name: value.decode('utf-8') for (name, _), value in zip(PROFILE_FIELDS, values[1:])}
    if encode_profile(result) != data:
        raise ValueError('Noncanonical profile')
    return result


def encode_descriptor(fields):
    action = fields.get('action', 1)
    if action not in ACTION_FIELDS:
        raise ValueError('Unsupported action')
    schema = DECISION_FIELDS + ACTION_FIELDS[action]
    expected = {name for name, _, _ in schema} - {'domain', 'schema_version', 'action'}
    if set(fields) - {'action'} != expected:
        raise ValueError('Descriptor fields do not match schema')
    fields = fields | {'domain': DECISION_DOMAIN, 'schema_version': 1, 'action': action}
    values = []
    for tag, (name, kind, size) in enumerate(schema, start=1):
        value = fields[name]
        if kind == 'uuid':
            encoded = uid(value)
        elif kind == 'int':
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ValueError('Expected a positive unsigned integer')
            encoded = value.to_bytes(size, 'big')
        elif kind == 'hex':
            encoded = bytes.fromhex(value)
        elif kind == 'text':
            encoded = value.encode('utf-8')
        else:
            encoded = value
        if (kind == 'text' and not 1 <= len(encoded) <= size) or (kind != 'text' and len(encoded) != size):
            raise ValueError('Invalid descriptor field length')
        values.append((tag, encoded))
    result = tlv(values)
    decode_descriptor(result)
    return result


def decode_descriptor(data):
    if len(data)>31 and data[31]==2:
        from .card_v3 import decode_descriptor as decode_v3
        return decode_v3(data)
    # Read action only after validating the fixed prefix boundaries.
    if len(data) < 37 or data[:4] != b'\x00\x01\x00\x17' or data[27:36] != b'\x00\x02\x00\x01\x01\x00\x03\x00\x01':
        raise ValueError('Invalid descriptor prefix')
    action = data[36]
    if action not in ACTION_FIELDS:
        raise ValueError('Unsupported action')
    schema = DECISION_FIELDS + ACTION_FIELDS[action]
    values = parse_tlv(data, len(schema))
    result = {}
    for (name, kind, size), value in zip(schema, values):
        if kind == 'text':
            if not 1 <= len(value) <= size or any(byte < 32 or byte == 127 for byte in value):
                raise ValueError('Invalid text length or controls')
            result[name] = value.decode('utf-8')
        else:
            if len(value) != size:
                raise ValueError('Invalid fixed field length')
            if kind == 'uuid':
                result[name] = str(uuid.UUID(bytes=value))
            elif kind == 'int':
                result[name] = int.from_bytes(value, 'big')
                if result[name] < 1:
                    raise ValueError('Expected a positive integer')
            elif kind == 'hex':
                result[name] = value.hex()
            else:
                result[name] = value
    if result['domain'] != DECISION_DOMAIN or result['schema_version'] != 1:
        raise ValueError('Unsupported decision domain, schema or action')
    if result['requester_id'] == result['approver_id'] or result['expires_at'] <= result['issued_at']:
        raise ValueError('Invalid decision identities or expiration')
    import re
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+', result['package_name']):
        raise ValueError('Invalid package name')
    if len(data) > 900:
        raise ValueError('Descriptor exceeds receipt capacity')
    return result


def decision_ticket(descriptor, challenge_expires_at):
    import hashlib
    fields = decode_descriptor(descriptor)
    return (CHALLENGE_DOMAIN + hashlib.sha256(descriptor).digest() + uid(fields['challenge_id'])
            + uid(fields['card_id']) + fields['key_version'].to_bytes(2, 'big')
            + challenge_expires_at.to_bytes(8, 'big'))


def signing_input(descriptor, counter, balance_before=None, balance_after=None):
    if not 1 <= counter <= 0xffffffffffffffff:
        raise ValueError('Invalid signing counter')
    if len(descriptor)>31 and descriptor[31]==2:
        from .card_v3 import DECISION_SIGNATURE_DOMAIN
        if balance_before is None or balance_after is None: raise ValueError('V3 quota proof required')
        return DECISION_SIGNATURE_DOMAIN+struct.pack('>QQQ',counter,int(balance_before),int(balance_after))+len(descriptor).to_bytes(4,'big')+descriptor
    return SIGNATURE_DOMAIN + counter.to_bytes(8, 'big') + len(descriptor).to_bytes(4, 'big') + descriptor


def decode_receipt(data):
    if data and data[0] in (2,3):
        from .card_v3 import receipt as decode_v3
        value=decode_v3(data)
        result={'kind':value['kind'],'sign_counter':str(value['counter']),
                'balance_before':str(value['before']),'balance_after':str(value['after']),
                'signature_hex':value['signature'].hex(),'receipt_hex':data.hex(),
                'signing_input_hex':value['signing_input'].hex()}
        if value['kind']=='DECISION':
            fields=value['details'].copy();fields['domain']=fields['domain'].decode('ascii');fields['version_code']=str(fields['version_code'])
            result.update(descriptor_hex=value['body'].hex(),descriptor=fields)
        else: result.update(grant=value['details'])
        return result
    if len(data) < 12 or data[0] != 1:
        raise ValueError('Invalid receipt')
    length = int.from_bytes(data[1:3], 'big')
    offset = 3 + length
    if offset + 9 > len(data) or len(data) != offset + 9 + data[offset + 8]:
        raise ValueError('Invalid receipt length')
    descriptor = data[3:offset]
    counter = int.from_bytes(data[offset:offset + 8], 'big')
    signature = data[offset + 9:]
    if not 8 <= len(signature) <= 80 or counter == 0:
        raise ValueError('Invalid receipt signature or counter')
    fields = decode_descriptor(descriptor)
    fields['domain'] = fields['domain'].decode('ascii')
    fields['version_code'] = str(fields['version_code'])
    return {'descriptor_hex': descriptor.hex(), 'descriptor': fields,
            'sign_counter': str(counter), 'signature_hex': signature.hex()}

def uid(value: str) -> bytes:
    return uuid.UUID(value).bytes

def enroll_ticket(enrollment_id, card_id, user_id, key_version, nonce):
    return ENROLL_DOMAIN + uid(enrollment_id) + uid(card_id) + uid(user_id) + struct.pack('>H', key_version) + nonce

def auth_ticket(challenge_id, card_id, user_id, expires_at, nonce, login_digest):
    return AUTH_DOMAIN + uid(challenge_id) + uid(card_id) + uid(user_id) + struct.pack('>Q', expires_at) + nonce + login_digest


def pin_state_ticket(challenge_id, card_id, user_id, expires_at, nonce, login_digest):
    return PIN_STATE_DOMAIN + uid(challenge_id) + uid(card_id) + uid(user_id) + struct.pack('>Q', expires_at) + nonce + login_digest

def public_point(key):
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)

def verify(point: bytes, signature: bytes, message: bytes):
    if len(point) != 65 or point[0] != 4:
        raise ValueError('Expected uncompressed P-256 public key')
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point).verify(signature, message, ec.ECDSA(hashes.SHA256()))

def command(ins, data=b'', *, extended=False):
    if len(data) > MAX_APDU_DATA:
        raise ValueError('APDU data exceeds 4096 bytes')
    p1=0
    if ins in (0x31,0x40,0x70) and len(data)>245:
        import base64
        data=base64.b64encode(data)
        p1=1
    if len(data)>MAX_APDU_DATA:
        raise ValueError('Encoded APDU data exceeds 4096 bytes')
    if not data:
        if extended:
            return bytes([0x80, ins, 0, 0, 0, 0x10, 0])
        return bytes([0x80, ins, 0, 0, 0])
    if extended or len(data) > 255:
        return bytes([0x80, ins, p1, 0, 0]) + struct.pack('>H', len(data)) + data + b'\x10\x00'
    return bytes([0x80, ins, p1, 0, len(data)]) + data

def envelope(ticket, signature):
    return struct.pack('>H', len(ticket)) + ticket + bytes([len(signature)]) + signature

def decode_info(data):
    if len(data) != 38 or data[0] != 1:
        raise ValueError('Unsupported applet protocol; old DemoApplet is not ReleasePass v1')
    return dict(protocol_version=data[0], personalized=bool(data[1]), retries=data[2],
                verified=bool(data[3]), key_version=int.from_bytes(data[4:6], 'big'),
                card_id=str(uuid.UUID(bytes=data[6:22])) if data[1] else None,
                user_id=str(uuid.UUID(bytes=data[22:38])) if data[1] else None)
