from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

User = get_user_model()


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)

    class Meta:
        model = User
        fields = ("email", "username", "password")

    def validate(self, attrs):
        # Validateurs AUTH_PASSWORD_VALIDATORS appliqués avec l'utilisateur en cours de création :
        # UserAttributeSimilarityValidator peut ainsi comparer le mot de passe à l'email et au username.
        candidate = User(email=attrs.get("email"), username=attrs.get("username"))
        try:
            validate_password(attrs["password"], user=candidate)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password": list(exc.messages)})
        return attrs

    def create(self, validated_data):
        return User.objects.create_user(**validated_data)


class UserProfileSerializer(serializers.ModelSerializer):
    # Seuls champs modifiables par l'utilisateur via PATCH /api/v1/auth/me/
    EDITABLE_FIELDS = ("username", "first_name", "last_name")

    class Meta:
        model = User
        fields = ("id", "email", "username", "first_name", "last_name", "date_joined")
        read_only_fields = ("id", "email", "date_joined")

    def update(self, instance, validated_data):
        # N'écrire que les champs de profil validés : un save() complet réécrirait tout l'utilisateur chargé au
        # début de la requête (is_active, mot de passe, is_staff, is_superuser…) et annulerait une modification
        # faite entre-temps (désactivation du compte, changement de mot de passe, retrait de droits).
        changed = [name for name in self.EDITABLE_FIELDS if name in validated_data]
        for name in changed:
            setattr(instance, name, validated_data[name])
        if changed:
            instance.save(update_fields=changed)
        return instance
